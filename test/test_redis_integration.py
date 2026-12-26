"""Run with PARSEHUB_TEST_REDIS=1 and a local Docker daemon."""

import asyncio
import os
import socket
import subprocess
import time
from contextlib import contextmanager
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from redis import Redis
from redis.asyncio import Redis as AsyncRedis
from redis.exceptions import RedisError
from test_api import FakeParseHub
from test_delivery import AUTH, app_with

from parsehub_api.distributed import RedisMediaTokenStore
from parsehub_api.media import MediaTarget, MediaTokenStore
from parsehub_api.rankings import PROVIDERS, RankItem
from parsehub_api.signing import REUSE_WINDOW


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def wait_for_redis(url):
    with Redis.from_url(url, socket_connect_timeout=0.2) as client:
        for _ in range(100):
            try:
                if client.ping():
                    return
            except RedisError:
                time.sleep(0.05)
    pytest.fail("Redis startup timed out")


@contextmanager
def redis_container():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    cid = docker("run", "-d", "-p", f"127.0.0.1:{port}:6379", "redis:7.4-alpine")
    try:
        url = "redis://" + docker("port", cid, "6379/tcp")
        wait_for_redis(url)
        yield cid, url
    finally:
        docker("rm", "-f", "-v", cid)


@pytest.mark.skipif(os.environ.get("PARSEHUB_TEST_REDIS") != "1", reason="opt-in isolated Docker integration")
def test_redis_recovery_and_adapter_contract():
    with redis_container() as (cid, url):
        with TestClient(app_with(FakeParseHub(), redis_url=url), raise_server_exceptions=False) as c:
            assert c.get("/health/ready").status_code == 200
            assert c.get("/api/v1/platforms", headers=AUTH).status_code == 200
            docker("stop", "-t", "1", cid)
            assert c.get("/health/live").status_code == 200
            assert c.get("/health/ready").status_code == 503
            assert c.get("/api/v1/platforms", headers=AUTH).status_code == 503
            with TestClient(app_with(FakeParseHub(), redis_url=url)) as cold:
                assert cold.get("/health/live").status_code == 200
                assert cold.get("/health/ready").status_code == 503
            docker("start", cid)
            wait_for_redis(url)
            assert c.get("/health/ready").status_code == 200
            assert c.get("/api/v1/platforms", headers=AUTH).status_code == 200

        async def contract():
            async with AsyncRedis.from_url(url, decode_responses=True) as redis:
                targets = [MediaTarget(f"https://example.org/{i}", "picture.jpg", {}) for i in range(3)]
                for store in [MediaTokenStore("fixture", 30), RedisMediaTokenStore(redis, "fixture", 30)]:
                    issued = await store.issue_many(targets)
                    assert [await store.resolve(t) for t in issued] == targets
                    assert await store.issue_many(targets) == issued
                keys = [key async for key in redis.scan_iter("parsehub:media:*")]
                assert len(keys) == len(targets)
                assert all([30 < await redis.ttl(key) <= 30 + REUSE_WINDOW for key in keys])

        async def shared_showcase():
            a, b = [
                app_with(FakeParseHub(), redis_url=url, youtube_region="CA", showcase_item_limit=3) for _ in range(2)
            ]
            calls = []

            async def provider(ctx):
                calls.append((ctx.youtube_region, ctx.limit))
                await asyncio.sleep(0.05)
                return [RankItem("youtube", 1, "shared result", "https://example.org/")]

            async with a.router.lifespan_context(a), b.router.lifespan_context(b):
                with patch.dict(PROVIDERS, {"youtube": provider}, clear=True):
                    refreshers = [app.state.showcase for app in [a, b]]
                    assert sum(await asyncio.gather(*(s.refresh_all(scheduled=True) for s in refreshers))) == 1
                    assert not await refreshers[0].refresh_all(scheduled=True)
                    for service in refreshers:
                        snapshot = await service.snapshot()
                        assert snapshot.youtube_selected == "CA"
                        assert snapshot.sections[0].items[0].title == "shared result"
                    assert calls == [("CA", 3)]
                    a.state.admin_store.set_showcase_config("youtube", item_limit=2)
                    assert await refreshers[0].refresh_all()
                    assert calls[-1] == ("CA", 2)

        asyncio.run(contract())
        asyncio.run(shared_showcase())
