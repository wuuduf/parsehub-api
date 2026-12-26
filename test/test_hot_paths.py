"""性能关键路径的回归测试。尽量断言结构（调用次数、并发数、输入长度），不依赖机器快慢。"""

import ast
import asyncio
import re
import socket
import ssl
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from test_api import FakeParseHub
from test_delivery import app_with

from parsehub import ParseHub
from parsehub.parsers.parser.tieba import TieBaParser
from parsehub.provider_api.tieba import TieBa, TieBaPhoto, TieBaPost, TieBaPostType
from parsehub.types import AniRef, ImageRef
from parsehub.utils import helpers, netguard
from parsehub.utils.downloader import SegmentDownloader
from parsehub.utils.helpers import match_url
from parsehub.utils.tls import shared_ssl_context
from parsehub_api import signing
from parsehub_api.media import MediaTarget, MediaTokenStore
from parsehub_api.rankings import RankItem
from parsehub_api.showcase import PlatformSection

SRC = Path(__file__).parents[1] / "src"
STATIC = SRC / "parsehub_api" / "static"
PUBLIC = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))]
PRIVATE = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", 443))]


# --- 链接提取 ---------------------------------------------------------------

CJK = "今天天气真不错我们一起去公园散步吧，"
LONG_URL = "https://www.xiaohongshu.com/explore/1?xsec_token=" + "Ab1-" * 300 + "&end=1"


@pytest.mark.parametrize("padding", [0, 150, 290, 300, 310, 319, 320, 321, 330, 1500, 7000])
@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("看这个 https://b23.tv/abc 复制打开", "https://b23.tv/abc"),
        ("(https://b23.tv/abc)", "https://b23.tv/abc"),
        ("( https://b23.tv/abc )", "https://b23.tv/abc"),
        ("[标题](https://b23.tv/abc)", "https://b23.tv/abc"),
        ("裸链接 b23.tv/abc 复制", "b23.tv/abc"),
        ("先出现 example.com/a 再出现 https://b23.tv/abc", "example.com/a"),
        (f"长链接 {LONG_URL} 结束", LONG_URL),
        (f"({LONG_URL})", LONG_URL),
    ],
    ids=["plain", "parens", "spaced-parens", "markdown", "bare", "bare-first", "long", "long-in-parens"],
)
def test_url_is_found_at_any_offset(padding, template, expected):
    for filler in (CJK * 400, "just some plain words " * 400):
        assert match_url(filler[:padding] + " " + template) == expected


@pytest.mark.parametrize("unit", [".com", "..com", "//.com", ":.com", "https://", "a.cn/", CJK])
def test_url_scan_is_bounded_for_hostile_input(unit):
    text = (unit * 8192)[:8192]
    scanned = []
    original = helpers._url_extractor.gen_urls

    def record(chunk, *args, **kwargs):
        scanned.append(len(chunk))
        return original(chunk, *args, **kwargs)

    match_url.cache_clear()
    with patch.object(helpers._url_extractor, "gen_urls", side_effect=record):
        found = match_url(text)
    # URLExtract 的耗时随单次输入长度平方增长。只有命中后补全链接那一次允许超过窗口。
    windows = scanned[:-1] if found else scanned
    assert max(windows) <= 512
    assert sum(windows) <= len(text) * 2  # 正则会在每个协议头前插入空格


def test_platform_detection_extracts_the_url_once():
    text = "回答 https://www.zhihu.com/question/1/answer/2 复制"
    hub = ParseHub()
    match_url.cache_clear()
    with patch.object(helpers, "_first_url", wraps=helpers._first_url) as extract:
        assert hub.get_platform(text).id == "zhihu"
        assert hub.get_parser(text) is not None
        assert match_url(text) == "https://www.zhihu.com/question/1/answer/2"
    assert extract.call_count == 2  # 命中窗口一次，补全链接一次


# --- 共享 TLS 配置 ------------------------------------------------------------


def test_every_http_client_reuses_the_shared_tls_context():
    missing = []
    for path in SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                continue
            if node.func.attr not in {"AsyncClient", "AsyncHTTPTransport"}:
                continue
            names = {keyword.arg for keyword in node.keywords}  # None 表示 **kwargs
            if not names & {"verify", "transport", None}:
                missing.append(f"{path.relative_to(SRC)}:{node.lineno}")
    assert missing == []


def test_building_clients_does_not_reload_certificates():
    context = shared_ssl_context()
    assert context.verify_mode is ssl.CERT_REQUIRED and context.check_hostname

    async def scenario():
        with patch("ssl.create_default_context", side_effect=AssertionError("CA bundle was loaded again")):
            for client in (
                netguard.guarded_client(timeout=5),
                netguard.guarded_client(timeout=5, proxy="http://127.0.0.1:9"),
                netguard.guarded_client(timeout=5, allow_private=True),
                SegmentDownloader("https://cdn.example/a.jpg", "a.jpg")._client(),
            ):
                await client.aclose()

    asyncio.run(scenario())


# --- 热榜封面链接 --------------------------------------------------------------


def clock(now):
    return patch.object(signing, "time", SimpleNamespace(time=lambda: now))


def test_showcase_token_is_stable_within_a_window_and_outlives_the_ttl():
    start = signing.REUSE_WINDOW * 2_000_000
    subject = "https://cdn.example/cover.jpg"
    issued = {}
    for offset in (0, 1, signing.REUSE_WINDOW - 1, signing.REUSE_WINDOW):
        with clock(start + offset):
            token, token_id, expires = signing.issue_token(b"k", 600, subject)
            assert signing.verify_token(b"k", token) == token_id
            assert 600 <= expires - (start + offset) <= 600 + signing.REUSE_WINDOW
            issued[offset] = token
    assert issued[0] == issued[1] == issued[signing.REUSE_WINDOW - 1] != issued[signing.REUSE_WINDOW]
    with clock(start):
        assert signing.issue_token(b"other", 600, subject)[1] != issued[0].split(".")[0]
        assert signing.issue_token(b"k", 600, subject + "?2")[0] != issued[0]
        # 用户自己的媒体链接仍然每次随机
        assert signing.issue_token(b"k", 600)[0] != signing.issue_token(b"k", 600)[0]


def test_reissued_tokens_do_not_crowd_out_other_downloads():
    async def scenario():
        store = MediaTokenStore("secret", ttl=600, max_items=4)
        covers = [MediaTarget(f"https://cdn.example/{i}.jpg", "cover", {}) for i in range(3)]
        first = await store.issue_many(covers)
        download, _ = await store.issue(MediaTarget("https://cdn.example/video.mp4", "video.mp4", {}))
        for _ in range(50):
            assert await store.issue_many(covers) == first
        assert (await store.resolve(download)).filename == "video.mp4"
        # 重新签发过的封面排到淘汰队列末尾，先被淘汰的是更早的链接
        await store.issue(MediaTarget("https://cdn.example/other.mp4", "other.mp4", {}))
        assert [await store.resolve(token) for token in first] == covers

    with clock(signing.REUSE_WINDOW * 2_000_000):
        asyncio.run(scenario())


def test_showcase_returns_the_same_cover_urls_on_every_visit():
    app = app_with(FakeParseHub())
    app.state.showcase._sections["bilibili"] = PlatformSection(
        "bilibili",
        "哔哩哔哩",
        [
            RankItem(
                "bilibili", i, f"t{i}", "https://b/", f"https://i0.hdslb.com/{i}.jpg", "a", "https://i0.hdslb.com/f"
            )
            for i in range(1, 4)
        ],
        1.0,
        True,
    )
    with clock(signing.REUSE_WINDOW * 2_000_000), TestClient(app) as client:
        visits = [client.get("/api/v1/showcase").json()["data"]["sections"][0]["items"] for _ in range(2)]
    assert visits[0] == visits[1]
    assert len({item["cover"] for item in visits[0]}) == 3
    assert "hdslb" not in str([item["cover"] for item in visits[0]])


# --- 首页预加载 ----------------------------------------------------------------


@pytest.mark.parametrize(("page", "entry"), [("discover.html", "discover.js"), ("index.html", "app.js")])
def test_pages_preload_exactly_what_the_entry_module_imports(page, entry):
    imported = set(re.findall(r'^import .* from "(/static/[^"]+)";', (STATIC / entry).read_text("utf-8"), re.M))
    preloaded = re.findall(r'<link rel="modulepreload" href="([^"]+)">', (STATIC / page).read_text("utf-8"))
    assert sorted(preloaded) == sorted(imported) and imported


def test_only_the_home_page_preloads_the_showcase():
    tag = '<link rel="preload" as="fetch" href="/api/v1/showcase" crossorigin="anonymous">'
    assert (STATIC / "discover.html").read_text("utf-8").count(tag) == 1
    assert "/api/v1/showcase" not in (STATIC / "index.html").read_text("utf-8")


# --- 贴吧图集 ------------------------------------------------------------------


def test_tieba_probes_images_concurrently_and_keeps_order():
    photos = [TieBaPhoto(f"https://img.example/{i}", f"https://img.example/{i}/s", i, i) for i in range(12)]
    clients, active, peak = [], 0, 0

    async def answer(request):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        index = int(request.url.path[1:])
        if index == 3:
            raise httpx.ReadTimeout("slow", request=request)
        if index == 6:
            return httpx.Response(404, headers={"content-type": "image/gif"})
        return httpx.Response(200, headers={"content-type": "image/gif" if index % 5 == 0 else "image/jpeg"})

    class Client(httpx.AsyncClient):
        def __init__(self, **kwargs):
            clients.append(self)
            super().__init__(transport=httpx.MockTransport(answer))

    post = TieBaPost(TieBaPostType.PHOTO, "标题", "正文", photos)
    with (
        patch.object(TieBa, "parse", new=AsyncMock(return_value=post)),
        patch("parsehub.parsers.parser.tieba.httpx.AsyncClient", new=Client),
    ):
        result = asyncio.run(TieBaParser()._do_parse("https://tieba.baidu.com/p/1"))

    assert len(clients) == 1
    assert 1 < peak <= 4
    assert [(m.url, m.thumb_url, m.width, m.height) for m in result.media] == [
        (p.url, p.thumb_url, p.width, p.height) for p in photos
    ]
    assert [type(m) for m in result.media] == [AniRef if i in {0, 5, 10} else ImageRef for i in range(12)]


# --- DNS 隔离 ------------------------------------------------------------------


def test_slow_dns_does_not_block_other_threaded_work():
    release = threading.Event()

    def stuck(*args, **kwargs):
        release.wait(10)
        return PUBLIC

    async def scenario():
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=2))
        with patch("socket.getaddrinfo", side_effect=stuck):
            lookups = [
                asyncio.create_task(netguard.validate_public_url(f"https://slow{i}.example/")) for i in range(12)
            ]
            try:
                await asyncio.sleep(0.05)
                # API Key 校验等都走默认线程池，DNS 卡住时必须照常返回
                assert await asyncio.wait_for(asyncio.to_thread(lambda: "ok"), 2) == "ok"
                assert not any(task.done() for task in lookups)
            finally:
                release.set()
                await asyncio.gather(*lookups)

    asyncio.run(scenario())


def test_dns_lookup_times_out_as_a_retryable_failure():
    release = threading.Event()

    async def scenario():
        with (
            patch("socket.getaddrinfo", side_effect=lambda *a, **k: release.wait(10)),
            patch.object(netguard, "DNS_TIMEOUT", 0.05),
            pytest.raises(netguard.OutboundError) as error,
        ):
            await netguard.validate_public_url("https://slow.example/")
        assert (error.value.code, error.value.retryable) == ("MEDIA_DNS_FAILED", True)

    try:
        asyncio.run(scenario())
    finally:
        release.set()


@pytest.mark.parametrize(
    ("second_answer", "error"),
    [
        (socket.gaierror("temporary failure"), httpx.ConnectError),
        ([PRIVATE], netguard.OutboundError),
    ],
    ids=["dns-failure-is-not-a-policy-rejection", "rebinding-is-still-rejected"],
)
def test_lookup_at_connect_time(second_answer, error):
    """预检通过后，连接时的第二次解析失败应可重试；解析到内网地址仍必须拒绝。"""
    answers = [PUBLIC, *(second_answer if isinstance(second_answer, list) else [second_answer])]

    async def scenario():
        async with netguard.guarded_client(timeout=5) as client:
            with patch("socket.getaddrinfo", side_effect=answers), pytest.raises(error) as raised:
                await netguard.open_stream(client, "GET", "https://cdn.example/a.jpg", headers={})
        if error is netguard.OutboundError:
            assert raised.value.code == "MEDIA_URL_REJECTED"

    asyncio.run(scenario())
