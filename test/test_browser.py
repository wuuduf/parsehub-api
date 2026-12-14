"""Opt-in browser regression. Run with PARSEHUB_TEST_BROWSER=1 and playwright-core on NODE_PATH."""

import gzip
import io
import os
import secrets
import socket
import subprocess
import threading
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
import uvicorn
from PIL import Image
from test_api import FakeParseHub, MediaHandler, media_server
from test_delivery import AUTH, app_with

from parsehub.types import LivePhotoRef, MultimediaParseResult, Platform


class BrowserParser(FakeParseHub):
    async def parse(self, text, **kwargs):
        result = MultimediaParseResult(
            title="实况照片",
            content="下载包内包含静态照片和配对视频。",
            media=[
                LivePhotoRef(
                    url=self.media_url,
                    ext="png",
                    video_url=self.media_url + "?motion",
                    video_ext="mp4" if text.endswith("fixture-b") else "mov",
                )
            ],
        )
        result.platform = Platform.XHS
        result.raw_url = "https://www.xiaohongshu.com/"
        return result


@contextmanager
def local_api(app):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning", ws="none"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.025)
            assert server.started
            yield url
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive()


@contextmanager
def artifact_bucket(use_s3, monkeypatch):
    if not use_s3:
        yield {}, None
        return
    import boto3

    user = "browser-fixture"
    secret = secrets.token_hex(24)
    for name, value in {
        "MINIO_ROOT_USER": user,
        "MINIO_ROOT_PASSWORD": secret,
        "AWS_ACCESS_KEY_ID": user,
        "AWS_SECRET_ACCESS_KEY": secret,
        "AWS_SESSION_TOKEN": "",
    }.items():
        monkeypatch.setenv(name, value)
    fixture = Path(__file__).with_name("Dockerfile.minio")
    image = subprocess.check_output(["docker", "build", "-q", "-"], input=fixture.read_text(), text=True).strip()
    cid = subprocess.check_output(
        [
            "docker",
            "run",
            "-d",
            "-p",
            "127.0.0.1::9000",
            "-e",
            "MINIO_ROOT_USER",
            "-e",
            "MINIO_ROOT_PASSWORD",
            image,
            "server",
            "/data",
        ],
        text=True,
    ).strip()
    try:
        endpoint = "http://" + subprocess.check_output(["docker", "port", cid, "9000/tcp"], text=True).strip()
        with httpx.Client(trust_env=False) as client:
            for _ in range(200):
                try:
                    if client.get(endpoint + "/minio/health/ready", timeout=1).is_success:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.05)
            else:
                pytest.fail("MinIO startup timed out")
        s3 = boto3.client("s3", endpoint_url=endpoint, region_name="us-east-1")
        s3.create_bucket(Bucket="browser-fixture")
        yield {"s3_bucket": "browser-fixture", "s3_endpoint": endpoint}, s3
    finally:
        subprocess.run(["docker", "rm", "-f", "-v", cid], check=True)


@pytest.mark.skipif(os.getenv("PARSEHUB_TEST_BROWSER") != "1", reason="opt-in Chrome integration")
@pytest.mark.parametrize("use_s3", [False, True], ids=["disk", "s3"])
def test_browser_download(tmp_path, monkeypatch, use_s3):
    parser = BrowserParser()
    picture = io.BytesIO()
    Image.new("RGB", (300, 160), "#497a88").save(picture, format="PNG")
    body = picture.getvalue()
    admin = secrets.token_urlsafe(24)
    with media_server(body) as parser.media_url, artifact_bucket(use_s3, monkeypatch) as (config, s3):
        app = app_with(parser, admin_token=admin, **config)
        with local_api(app) as url:
            subprocess.run(
                ["node", str(Path(__file__).with_name("browser-smoke.cjs")), url, str(tmp_path)],
                env={
                    **os.environ,
                    "BROWSER_ADMIN_TOKEN": admin,
                    "BROWSER_ARTIFACT_ORIGIN": config.get("s3_endpoint", url),
                },
                check=True,
                timeout=120,
            )
            with zipfile.ZipFile(tmp_path / "download.zip") as archive:
                assert archive.namelist() == ["m_1.png", "m_1_live.mp4"]
                assert all(archive.read(name) == body for name in archive.namelist())
            if s3:
                assert s3.list_objects_v2(Bucket="browser-fixture")["KeyCount"] == 2
        if s3:
            assert s3.list_objects_v2(Bucket="browser-fixture")["KeyCount"] == 0


def test_media_limits_and_encoding_over_http():
    body = b"streamed media" * 12
    compressed = gzip.compress(body)
    limit = len(compressed) + 1
    first_chunk_read = threading.Event()

    class StreamSource(MediaHandler):
        def do_GET(self):
            if self.path.endswith("?encoded"):
                self.send_response(200)
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(compressed)))
                self.end_headers()
                self.wfile.write(compressed)
            elif self.path.endswith("?unknown"):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body[:5])
                self.wfile.flush()
                first_chunk_read.wait(timeout=5)
                self.wfile.write(body[5:])
            else:
                super().do_GET()

    parser = FakeParseHub()
    with (
        media_server(body, StreamSource) as origin,
        local_api(app_with(parser, media_max_bytes=limit, metrics_token="metrics-secret")) as base,
    ):
        with httpx.Client(base_url=base, trust_env=False) as client:

            def resolve(mode):
                parser.media_url = origin + "?" + mode
                response = client.post("/api/v1/resolve", headers=AUTH, json={"input": mode, "delivery": "proxy"})
                return response.json()["data"]["media"][0]["url"]

            normal = resolve("normal")
            assert client.get(normal).status_code == 413
            partial = client.get(normal, headers={"Range": "bytes=2-5"})
            assert partial.status_code == 206 and partial.content == body[2:6]
            with client.stream("GET", resolve("encoded")) as response:
                assert response.headers["content-encoding"] == "gzip"
                assert b"".join(response.iter_raw()) == compressed
            with client.stream("GET", resolve("unknown")) as response:
                assert response.status_code == 200
                stream = response.iter_raw()
                assert next(stream) == body[:5]
                first_chunk_read.set()
                with pytest.raises(httpx.RemoteProtocolError):
                    list(stream)
            metrics = client.get("/metrics", headers={"Authorization": "Bearer metrics-secret"})
            assert 'reason="size_limit"' in metrics.text


@pytest.mark.skipif(os.getenv("PARSEHUB_TEST_BROWSER") != "1", reason="opt-in Chrome integration")
@pytest.mark.parametrize(
    "scenario", ["admin", "session", "regions", "discovery", "glass", "compatibility", "video", "collections"]
)
def test_browser_feedback(scenario, tmp_path):
    with local_api(app_with(FakeParseHub())) as url:
        subprocess.run(
            ["node", str(Path(__file__).with_name("browser-feedback.cjs")), scenario, url, str(tmp_path)],
            check=True,
            timeout=90,
        )
