import asyncio
import io
import sqlite3
import time
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from test_api import FakeParseHub, MediaHandler, media_server

from parsehub.types import LivePhotoRef, MultimediaParseResult, Platform, VideoRef
from parsehub_api.admin_store import AdminStore
from parsehub_api.circuit import CircuitBreaker
from parsehub_api.errors import APIError
from parsehub_api.jobs import JobManager
from parsehub_api.main import create_app
from parsehub_api.media import MediaGateway, MediaTarget
from parsehub_api.rankings import PROVIDERS
from parsehub_api.settings import Settings

AUTH = {"Authorization": "Bearer fixture-a"}
OTHER = {"Authorization": "Bearer fixture-b"}


def app_with(parser, **overrides):
    settings = {
        "admin_db_path": ":memory:",
        "showcase_enabled": False,
        "api_keys": ("fixture-a", "fixture-b"),
        "allow_private_media": True,
        "job_max_bytes": 4096,
        "rate_limit_requests": 1000,
    }
    return create_app(parser=parser, settings=Settings(**(settings | overrides)))


def wait_job(client, path, expected="succeeded"):
    for _ in range(150):
        data = client.get(path, headers=AUTH).json()["data"]
        if data["status"] == expected:
            return data
        assert data["status"] not in {"failed", "cancelled"}, data
        time.sleep(0.02)
    pytest.fail(f"job did not reach {expected}")


class MediaFixture(FakeParseHub):
    async def parse(self, text, **kwargs):
        result = MultimediaParseResult(
            title="photo",
            media=[
                LivePhotoRef(url=self.media_url, video_url=self.media_url + "?paired", video_ext="mov"),
                VideoRef(url=self.media_url),
            ],
        )
        result.platform = Platform.XHS
        result.dl = SimpleNamespace(
            info_json={
                "formats": [
                    {
                        "url": self.media_url + "?quality",
                        "vcodec": "h264",
                        "acodec": "aac",
                        "ext": "webm",
                        "http_headers": {"X-Media-Fixture": "value"},
                    }
                ]
            }
        )
        return result


def test_files_quota_owner_and_restart(tmp_path):
    parser = MediaFixture()
    opts = {"job_dir": str(tmp_path / "spool"), "daily_quota": 2}
    with media_server(b"contents") as parser.media_url, TestClient(app_with(parser, **opts)) as first:
        post = {"input": "sample", "delivery": "proxy"}
        short = first.post("/api/v1/shortcut/resolve", json=post, headers=AUTH).json()["data"]
        assert (len(short["images"]), len(short["videos"])) == (1, 2)
        job = first.post("/api/v1/jobs", json=post, headers=AUTH).json()["data"]
        path = "/api/v1/jobs/" + job["id"]
        wait_job(first, path)
        assert first.post("/api/v1/resolve", json=post, headers=AUTH).status_code == 429
        for method, suffix in [("GET", ""), ("DELETE", ""), ("GET", "/download"), ("POST", "/download-ticket")]:
            assert first.request(method, path + suffix, headers=OTHER).status_code == 404
        with TestClient(app_with(parser, **opts)) as peer:
            assert peer.get(path, headers=AUTH).json()["data"]["download_ready"]
            url = first.post(path + "/download-ticket", headers=AUTH).json()["data"]["url"]
            assert peer.post(path + "/download-ticket", headers=AUTH).status_code == 200
            archive = peer.get(url)
            assert first.get(url).content == archive.content
            with zipfile.ZipFile(io.BytesIO(archive.content)) as z:
                assert z.namelist() == ["m_1.jpg", "m_1_live.mov", "m_2.webm"]
                assert all(z.read(name) == b"contents" for name in z.namelist())
    with TestClient(app_with(parser, **opts)) as reopened:
        granted = reopened.post(path + "/download-ticket", headers=AUTH)
        assert "HttpOnly" in granted.headers["set-cookie"]
        assert reopened.get(granted.json()["data"]["url"]).content == archive.content


def test_failed_files_and_idle_ttl(tmp_path):
    async def scenario():
        manager = JobManager(
            directory=str(tmp_path), ttl=1, max_files=4, max_bytes=40, allow_private=True, max_concurrent=1
        )

        async def fail(key, target, path, total):
            path.write_bytes(b"partial")
            raise OSError("private upstream detail")

        with patch.object(manager, "_download", side_effect=fail):
            try:
                job = await manager.create("owner", [MediaTarget("http://example.org", "one.jpg", {})])
                for _ in range(100):
                    current = await manager.get(job.id, "owner")
                    if current.status == "failed" and not (manager.root / job.id).exists():
                        break
                    await asyncio.sleep(0.02)
                assert current.status == "failed" and not (manager.root / job.id).exists()
                assert "private" not in current.error
                await asyncio.sleep(2.1)
                with pytest.raises(APIError, match="不存在"):
                    await manager.get(job.id, "owner")
            finally:
                await manager.close()

    asyncio.run(scenario())


def test_proxy_credential_migration_and_cookie_only_updates(tmp_path):
    path = tmp_path / "admin.db"
    store = AdminStore(str(path), "local-fixture")
    store.close()
    import secrets

    password = secrets.token_hex(8)
    raw = f"https://fixture:{password}@example.org:8899"
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO platform_credentials(platform,proxy,updated_at) VALUES ('xhs',?,0)", (raw,))
    store = AdminStore(str(path), "local-fixture")
    try:
        row = store.list_credentials([{"id": "xhs", "name": "XHS"}])[0]
        assert row["proxy"] == "https://example.org:8899"
        store.set_credential("xhs", "session=demo", None, preserve_proxy=True)
        assert store.get_credential("xhs").proxy == raw
        with sqlite3.connect(path) as conn:
            assert password not in conn.execute("SELECT proxy FROM platform_credentials").fetchone()[0]
        store.set_credential("xhs", None, None)
        assert store.get_credential("xhs").proxy is None
    finally:
        store.close()


def test_waiters_release_expired_flight_and_half_open_probe():
    async def scenario():
        parser = FakeParseHub()
        app = app_with(parser, cache_ttl=1)
        entered, release = asyncio.Event(), asyncio.Event()
        parse = parser.parse

        async def slow(text, **kwargs):
            entered.set()
            await release.wait()
            return await parse(text, **kwargs)

        parser.parse = slow
        async with app.router.lifespan_context(app):
            r = app.state.resolver
            a = asyncio.create_task(r.resolve("https://example.com/post", include_content=True))
            await entered.wait()
            a.cancel()
            await asyncio.gather(a, return_exceptions=True)
            release.set()
            await asyncio.sleep(1.1)
            _, hit = await r.resolve("分享 https://example.com/post", include_content=True)
            assert not hit and parser.parse_calls == 2
            _, hit = await r.resolve("另一个标题 https://example.com/post", include_content=True)
            assert hit and parser.parse_calls == 2
        breaker = CircuitBreaker(1, 0)
        await breaker.failure("xhs")

        async def probe():
            if not await breaker.allow("xhs"):
                return False
            await asyncio.sleep(0.02)
            await breaker.success("xhs")
            return True

        assert sum(await asyncio.gather(*(probe() for _ in range(4)))) == 1

    asyncio.run(scenario())


class Chunks(httpx.AsyncByteStream):
    def __init__(self, *chunks):
        self.chunks = chunks

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk


def test_proxy_stream_failure_and_raw_encoding():
    async def scenario():
        gateway = MediaGateway(timeout=1, max_bytes=4, allow_private=True)

        async def response(stream, headers):
            request = SimpleNamespace(method="GET", headers={})
            upstream = httpx.Response(200, stream=stream, headers=headers)
            with patch("parsehub_api.media.open_stream", new=AsyncMock(return_value=upstream)):
                return await gateway.proxy(request, MediaTarget("http://example.org", "demo", {}))

        r = await response(Chunks(b"ab", b"cde"), {})
        stream = r.body_iterator
        assert await anext(stream) == b"ab"
        with pytest.raises(RuntimeError, match="size limit"):
            await anext(stream)
        r = await response(Chunks(b"raw"), {"Content-Encoding": "gzip", "Content-Length": "3"})
        assert r.headers["content-encoding"] == "gzip" and b"".join([part async for part in r.body_iterator]) == b"raw"

    asyncio.run(scenario())


def test_platform_isolation_and_queue_timeout():
    async def scenario():
        parser = FakeParseHub()
        parser.get_platform = lambda text: Platform.WEIBO if "fast" in text else Platform.XHS
        entered, release = asyncio.Event(), asyncio.Event()
        parse = parser.parse

        async def gated(text, **kwargs):
            if "fast" not in text:
                entered.set()
                await release.wait()
            return await parse(text, **kwargs)

        parser.parse = gated
        app = app_with(parser, max_concurrent_parse=2, platform_concurrency=1, queue_timeout=1, parse_timeout=5)
        async with app.router.lifespan_context(app):
            resolver = app.state.resolver
            a = asyncio.create_task(resolver.resolve("slow-1", include_content=True))
            await entered.wait()
            try:
                queued = asyncio.create_task(resolver.resolve("slow-2", include_content=True))
                await asyncio.wait_for(resolver.resolve("fast", include_content=True), timeout=0.8)
                with pytest.raises(APIError) as error:
                    await queued
                assert error.value.code == "PARSE_QUEUE_TIMEOUT"
            finally:
                release.set()
                await a

    asyncio.run(scenario())


def test_default_quality_and_alternate_send_their_own_headers():
    class QualityParser(MediaFixture):
        async def parse(self, text, **kwargs):
            result = await super().parse(text, **kwargs)
            formats = result.dl.info_json["formats"]
            result.media[1].width, result.media[1].height = 1920, 1080
            formats[0].update(width=1280, height=720, http_headers={"X-High": "yes"})
            formats.append(dict(formats[0], height=1080, width=1920, protocol="m3u8_native"))
            formats.append(dict(formats[0], height=360, url=self.media_url + "?low", http_headers={"X-Low": "yes"}))
            return result

    class Upstream(MediaHandler):
        def do_GET(self):
            if self.path.endswith("?quality"):
                valid = self.headers.get("X-High") == "yes" and "X-Low" not in self.headers
            elif self.path.endswith("?low"):
                valid = self.headers.get("X-Low") == "yes" and "X-High" not in self.headers
            else:
                valid = "X-High" not in self.headers and "X-Low" not in self.headers
            if not valid:
                self.send_error(403)
                return
            self.body = self.path.encode()
            super().do_GET()

    parser = QualityParser()
    with media_server(b"", Upstream) as parser.media_url, TestClient(app_with(parser)) as client:
        post = {"input": "sample", "delivery": "proxy"}
        data = client.post("/api/v1/resolve", json=post, headers=AUTH).json()["data"]
        video = data["media"][1]
        assert (video["width"], video["height"]) == (1280, 720)
        for target, expected in zip([video, *video["qualities"]], [b"?quality", b"?quality", b"?low"], strict=True):
            assert client.get(target["url"]).content.endswith(expected)
        job = client.post("/api/v1/jobs", json=post, headers=AUTH).json()["data"]
        path = "/api/v1/jobs/" + job["id"]
        wait_job(client, path)
        with zipfile.ZipFile(io.BytesIO(client.get(path + "/download", headers=AUTH).content)) as archive:
            assert archive.read("m_2.webm").endswith(b"?quality")


def test_inflight_job_recovery_queue_and_cancellation(tmp_path):
    async def scenario(url):
        opts = {
            "directory": str(tmp_path),
            "ttl": 30,
            "max_files": 2,
            "max_bytes": 100,
            "allow_private": True,
            "max_concurrent": 1,
            "max_pending": 1,
        }
        targets = [MediaTarget(url, "photo.png", {})]
        entered = asyncio.Event()

        async def stall(key, target, path, total):
            path.write_bytes(b"partial")
            entered.set()
            await asyncio.Future()

        first = JobManager(**opts)
        with patch.object(first, "_download", side_effect=stall):
            try:
                job = await first.create("owner", targets)
                await asyncio.wait_for(entered.wait(), timeout=3)
                queued = await first.create("owner", targets)
                with pytest.raises(APIError) as full:
                    await first.create("owner", targets)
                assert full.value.code == "JOB_QUEUE_FULL"
                assert (await first.cancel(queued.id, "owner")).status == "cancelled"
            finally:
                await first.close()
        second = JobManager(**opts)
        try:
            second.start()
            async with asyncio.timeout(5):
                while (await second.get(job.id, "owner")).status != "succeeded":
                    await asyncio.sleep(0.01)
            with zipfile.ZipFile((await second.get(job.id, "owner")).output_path) as archive:
                assert archive.read("photo.png") == b"recovered"
            await second.cancel(job.id, "owner")
            async with asyncio.timeout(4):
                while (tmp_path / job.id).exists():
                    await asyncio.sleep(0.02)
            assert not (tmp_path / queued.id).exists()
        finally:
            await second.close()

        limited = JobManager(**opts, disk_budget=1)
        try:
            job = await limited.create("owner", targets)
            async with asyncio.timeout(4):
                while (await limited.get(job.id, "owner")).status != "failed":
                    await asyncio.sleep(0.01)
            assert "空间不足" in (await limited.get(job.id, "owner")).error
            assert not (tmp_path / job.id).exists()
        finally:
            await limited.close()

    with media_server(b"recovered") as url:
        asyncio.run(scenario(url))


def test_showcase_and_parser_errors_hide_credentials(caplog):
    secret = "fixture-private-value"
    parser = FakeParseHub()
    app = app_with(parser)
    with TestClient(app) as client:

        async def failed_provider(ctx):
            raise RuntimeError(secret)

        with patch.dict(PROVIDERS, {"youtube": failed_provider}, clear=True):
            client.portal.call(app.state.showcase.refresh_all)
            snapshot = client.get("/api/v1/showcase")
            assert snapshot.json()["data"]["sections"][0]["ok"] is False
            assert secret not in snapshot.text
        from parsehub.errors import ParseError

        with patch.object(parser, "parse", side_effect=ParseError(secret)):
            failed = client.post("/api/v1/resolve", json={"input": "failed"}, headers=AUTH)
            assert failed.status_code == 502 and secret not in failed.text
        assert "showcase refresh failed" in caplog.text
        assert secret not in caplog.text


def test_interactive_docs_setting_applies_to_all_html_entry_points():
    with TestClient(app_with(FakeParseHub(), docs_enabled=False)) as client:
        for path in ["/docs", "/redoc", "/static/api-docs/swagger.html", "/static/api-docs/redoc.html"]:
            assert client.get(path).status_code == 404
        assert client.get("/openapi.json").status_code == 200


def test_worker_retries_recovery_after_write_lock_without_blocking_event_loop(tmp_path):
    from parsehub_api.job_store import JobStore

    async def scenario():
        store = JobStore(tmp_path, "test")
        try:
            job = await store.create("owner", [MediaTarget("https://example.org", "file", {})], 1)
            assert await store.start_job(job.id)
            with sqlite3.connect(tmp_path / "catalog.db") as locker:
                locker.execute("BEGIN IMMEDIATE")
                claim = asyncio.ensure_future(store.claim_worker())
                await asyncio.sleep(0.05)
                assert not claim.done(), "SQLite write lock blocked the event loop"
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    await claim
            assert (await store.get(job.id, "owner")).status == "running"
            assert await store.claim_worker()
            assert (await store.get(job.id, "owner")).status == "queued"
            assert await store.cleanup_batch("") == [(job.id, None)]
        finally:
            await store.close()

    asyncio.run(scenario())


def test_remote_cleanup_allows_new_job_but_precedes_same_job_retry(tmp_path):
    async def scenario(url):
        deleting, release = asyncio.Event(), asyncio.Event()
        uploads = []

        class Artifacts:
            def key_for(self, key):
                return key

            async def upload(self, key, path):
                uploads.append(key)
                return key

            async def delete(self, key):
                deleting.set()
                await release.wait()

        manager = JobManager(
            directory=str(tmp_path),
            ttl=60,
            max_files=2,
            max_bytes=100,
            allow_private=True,
            max_concurrent=1,
            artifact_store=Artifacts(),
        )
        targets = [MediaTarget(url, "file", {})]
        try:
            old = await manager.store.create("owner", targets, 2)
            assert await manager.store.start_job(old.id)
            await manager.store.set_artifact(old.id, old.id)
            manager.start()
            async with asyncio.timeout(8):
                await deleting.wait()

                async def fail_partial(key, target, path, total):
                    path.write_bytes(b"partial")
                    raise OSError("interrupted")

                with patch.object(manager, "_download", side_effect=fail_partial):
                    failed = await manager.create("owner", targets)
                    while (await manager.get(failed.id, "owner")).status != "failed" or (tmp_path / failed.id).exists():
                        await asyncio.sleep(0.01)
                new = await manager.create("owner", targets)
                while (await manager.get(new.id, "owner")).status != "succeeded":
                    await asyncio.sleep(0.01)
                assert uploads == [new.id]
                assert (await manager.get(old.id, "owner")).status == "queued"
                release.set()
                while (await manager.get(old.id, "owner")).status != "succeeded":
                    await asyncio.sleep(0.01)
                assert uploads == [new.id, old.id]
        finally:
            release.set()
            await manager.close()

    with media_server(b"file") as url:
        asyncio.run(scenario(url))


def test_spool_gauge_during_zip_and_after_cancellation(tmp_path):
    import threading

    from parsehub_api.jobs import _zip_directory

    async def scenario(url):
        zipped, release = threading.Event(), threading.Event()

        def slow_zip(files, output):
            _zip_directory(files, output)
            zipped.set()
            assert release.wait(timeout=8)

        manager = JobManager(
            directory=str(tmp_path), ttl=60, max_files=1, max_bytes=80, allow_private=True, max_concurrent=1
        )
        with patch("parsehub_api.jobs._zip_directory", side_effect=slow_zip):
            try:
                job = await manager.create("owner", [MediaTarget(url, "file", {})])
                assert await asyncio.to_thread(zipped.wait, 5)
                expected = 4 + (tmp_path / job.id / "media.zip").stat().st_size
                gauges = await manager.gauges()
                assert gauges["job_staged_bytes"] == expected and gauges["job_downloaded_bytes"] == 4
                await manager.cancel(job.id, "owner")
                gauges = await manager.gauges()
                assert gauges["job_staged_bytes"] == expected and gauges["job_downloaded_bytes"] == 0
                release.set()
                async with asyncio.timeout(5):
                    while (await manager.gauges())["job_staged_bytes"]:
                        await asyncio.sleep(0.01)
            finally:
                release.set()
                await manager.close()

    with media_server(b"file") as url:
        asyncio.run(scenario(url))


def test_ytdlp_split_only_rejects_watch_page_for_resolve_and_zip():
    from parsehub.parsers.parser.youtube import YtbParse

    class Parser(FakeParseHub):
        async def parse(self, text, **kwargs):
            extractor = YtbParse()
            info = {
                "title": "Split tracks",
                "thumbnail": "",
                "description": "",
                "formats": [
                    {"url": "https://cdn.example/video", "vcodec": "h264", "acodec": "none"},
                    {"url": "https://cdn.example/audio", "vcodec": "none", "acodec": "aac"},
                    {"url": "https://cdn.example/list", "vcodec": "h264", "acodec": "aac", "protocol": "m3u8_native"},
                ],
            }
            with patch.object(extractor, "_extract_info", new=AsyncMock(return_value=info)):
                result = await extractor._do_parse(text)
            result.platform = Platform.YOUTUBE
            return result

    with TestClient(app_with(Parser())) as client:
        for path in ("resolve", "shortcut/resolve", "jobs"):
            response = client.post("/api/v1/" + path, headers=AUTH, json={"input": "https://example.org/watch?v=a"})
            assert response.status_code == 422
            assert response.json()["error"]["code"] == "MEDIA_FORMAT_UNAVAILABLE"


def test_running_job_retries_terminal_write_after_lock(tmp_path):
    connect = sqlite3.connect

    def short_wait(path, **options):
        options.setdefault("timeout", 0.05)
        return connect(path, **options)

    async def scenario():
        mgr = JobManager(
            directory=str(tmp_path), ttl=30, max_files=1, max_bytes=100, max_concurrent=1, allow_private=True
        )
        entered, release = asyncio.Event(), asyncio.Event()

        async def download(key, target, path, total):
            entered.set()
            await release.wait()
            path.write_bytes(b"file")
            return 4

        try:
            target = MediaTarget("https://example.org/file", "file", {})
            with (
                patch("parsehub_api.job_store.sqlite3.connect", side_effect=short_wait),
                patch.object(mgr, "_download", side_effect=download),
            ):
                job = await mgr.store.create("owner", [target], 1)
                assert await mgr.store.claim_worker()
                await mgr._tick()
                await asyncio.wait_for(entered.wait(), 3)
                with connect(tmp_path / "catalog.db") as locker:
                    locker.execute("BEGIN IMMEDIATE")
                    release.set()
                    async with asyncio.timeout(3):
                        while not mgr.active[job.id].done():
                            await asyncio.sleep(0.01)
                    assert isinstance(mgr.active[job.id].exception(), sqlite3.OperationalError)
                    with pytest.raises(sqlite3.OperationalError, match="locked"):
                        await mgr._tick()
                    assert job.id in mgr.active
                await mgr._tick()
                assert (await mgr.get(job.id, "owner")).status == "failed"
                assert job.id not in mgr.active
                assert (await mgr.store.create("owner", [target], 1)).status == "queued"
        finally:
            release.set()
            await mgr.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("old_status", ["failed", "cancelled"])
def test_disk_budget_waits_for_local_reclaim(tmp_path, old_status):
    import shutil
    import threading

    async def scenario(url):
        reserve = 2 * 100 + 2048 + 65536
        mgr = JobManager(
            directory=str(tmp_path),
            ttl=30,
            max_files=1,
            max_bytes=100,
            disk_budget=reserve,
            max_concurrent=1,
            allow_private=True,
        )
        targets = [MediaTarget(url, "file", {})]
        deleting, release = threading.Event(), threading.Event()
        remove = shutil.rmtree
        try:
            assert await mgr.store.claim_worker()
            old = await mgr.store.create("owner", targets, 2)
            await mgr.store.start_job(old.id)
            path = tmp_path / old.id
            path.mkdir()
            (path / "media.zip").write_bytes(b"x" * 100)
            if old_status == "failed":
                await mgr.store.fail(old.id, "interrupted")
            else:
                await mgr.store.succeed(old.id, 100)
                await mgr.store.cancel(old.id, "owner")

            def delay_old(directory, *args, **kwargs):
                if directory == path:
                    deleting.set()
                    assert release.wait(timeout=5)
                return remove(directory, *args, **kwargs)

            with patch("parsehub_api.jobs.shutil.rmtree", side_effect=delay_old):
                new = await mgr.store.create("owner", targets, 2)
                await mgr._tick()
                assert await asyncio.to_thread(deleting.wait, 3)
                await mgr._tick()
                assert (await mgr.get(new.id, "owner")).status == "queued"
                assert new.id not in mgr.active
                release.set()
                mgr.start()
                async with asyncio.timeout(5):
                    while (await mgr.get(new.id, "owner")).status != "succeeded":
                        await asyncio.sleep(0.01)
                assert not path.exists()
                assert (await mgr.gauges())["job_staged_bytes"] <= reserve
        finally:
            release.set()
            await mgr.close()

    with media_server(b"ok") as url:
        asyncio.run(scenario(url))


def test_independent_tickets_preserve_legacy_cookie_until_expiry(tmp_path):
    import hashlib

    from parsehub_api.job_store import JobStore

    async def scenario():
        store = JobStore(tmp_path, "test")
        try:
            job = await store.create("owner", [MediaTarget("https://example.org/file", "file", {})], 1)
            await store.start_job(job.id)
            await store.succeed(job.id, 10)
            # A two-minute cookie issued by a worker using the previous schema.
            now = time.time()
            legacy = "legacy-ticket"
            with sqlite3.connect(tmp_path / "catalog.db") as conn:
                conn.execute(
                    "UPDATE jobs SET ticket=?, ticket_expires=? WHERE id=?",
                    (hashlib.sha256(legacy.encode()).hexdigest(), now + 2, job.id),
                )
            new = await store.ticket(job.id, "owner")
            assert await store.ticket_owner(job.id, legacy) == await store.ticket_owner(job.id, new) == "owner"
            with patch("parsehub_api.job_store.time.time", return_value=now + 5):
                with pytest.raises(APIError) as expired:
                    await store.ticket_owner(job.id, legacy)
                assert expired.value.status_code == 401
                assert await store.ticket_owner(job.id, new) == "owner"
            await store.cancel(job.id, "owner")
            with pytest.raises(APIError) as cancelled:
                await store.ticket_owner(job.id, new)
            assert cancelled.value.status_code == 401
        finally:
            await store.close()

    asyncio.run(scenario())
