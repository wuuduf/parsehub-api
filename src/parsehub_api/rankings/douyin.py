from __future__ import annotations

from typing import Any
from urllib.parse import quote, urlencode

import httpx

from parsehub.provider_api.douyin import ABogus
from parsehub.utils.tls import shared_ssl_context

from .base import DEFAULT_UA, FetchContext, RankItem

HOT_URL = "https://www.douyin.com/aweme/v1/web/hot/search/list/"
_BASE = {
    "device_platform": "webapp",
    "aid": "6383",
    "channel": "channel_pc_web",
    "pc_client_type": "1",
    "version_code": "290100",
    "version_name": "29.1.0",
    "cookie_enabled": "true",
    "screen_width": "1920",
    "screen_height": "1080",
    "browser_language": "zh-CN",
    "browser_platform": "Win32",
    "browser_name": "Chrome",
    "browser_version": "130.0.0.0",
    "browser_online": "true",
    "engine_name": "Blink",
    "engine_version": "130.0.0.0",
    "os_name": "Windows",
    "os_version": "10",
    "cpu_core_num": "12",
    "device_memory": "8",
    "platform": "PC",
    "downlink": "10",
    "effective_type": "4g",
    "detail_list": "1",
    "source": "6",
}


def parse(payload: Any, limit: int) -> list[RankItem]:
    data = payload.get("data", {}) if isinstance(payload, dict) else {}
    word_list = data.get("word_list") or []
    items: list[RankItem] = []
    for entry in word_list:
        if not isinstance(entry, dict):
            continue
        word = entry.get("word")
        if not word:
            continue
        # Douyin hot search entries have no post cover → the UI falls back to the platform icon.
        items.append(
            RankItem(
                platform="douyin",
                rank=len(items) + 1,
                title=word,
                url="https://www.douyin.com/search/" + quote(word),
            )
        )
        if len(items) >= limit:
            break
    return items


async def fetch(ctx: FetchContext) -> list[RankItem]:
    params = dict(_BASE)
    a_bogus = ABogus().get_value(params)
    url = f"{HOT_URL}?{urlencode(params)}&a_bogus={quote(a_bogus, safe='')}"
    headers = {"User-Agent": DEFAULT_UA, "Referer": "https://www.douyin.com/hot", "Accept": "application/json"}
    if ctx.cookie:
        headers["Cookie"] = ctx.cookie
    async with httpx.AsyncClient(
        timeout=15, follow_redirects=True, proxy=ctx.proxy, verify=shared_ssl_context()
    ) as client:
        response = await client.get(url, headers=headers)
        response.raise_for_status()
        return parse(response.json(), ctx.limit)
