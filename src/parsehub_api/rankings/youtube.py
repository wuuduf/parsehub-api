"""YouTube hot list via the official Data API v3 (chart=mostPopular).

YouTube removed its public Trending feed, so the reliable "hot" source is now
the Data API's mostPopular chart, which needs a (free) API key. Without a key
this provider raises so the platform is reported as unconfigured rather than
silently empty.
"""

from __future__ import annotations

from typing import Any

from .base import FetchContext, RankItem, fetch_json

API_URL = "https://www.googleapis.com/youtube/v3/videos"

# Selectable regions offered in the admin panel (ISO 3166-1 alpha-2 -> label).
REGIONS: dict[str, str] = {
    "US": "美国",
    "HK": "香港",
    "TW": "台湾",
    "JP": "日本",
    "KR": "韩国",
    "GB": "英国",
    "SG": "新加坡",
    "CA": "加拿大",
    "AU": "澳大利亚",
    "DE": "德国",
    "FR": "法国",
    "IN": "印度",
}
DEFAULT_REGIONS = ("US", "HK", "JP", "GB")


class YouTubeNotConfigured(RuntimeError):
    pass


def parse(payload: Any, limit: int) -> list[RankItem]:
    entries = (payload or {}).get("items", []) if isinstance(payload, dict) else []
    items: list[RankItem] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        vid = entry.get("id")
        snippet = entry.get("snippet") or {}
        title = snippet.get("title")
        if not vid or not title:
            continue
        thumbs = snippet.get("thumbnails") or {}
        thumb = (thumbs.get("medium") or thumbs.get("high") or thumbs.get("default") or {}).get("url")
        items.append(
            RankItem(
                platform="youtube",
                rank=len(items) + 1,
                title=title,
                url=f"https://www.youtube.com/watch?v={vid}",
                cover_url=thumb,
                author_name=snippet.get("channelTitle"),
            )
        )
        if len(items) >= limit:
            break
    return items


async def fetch(ctx: FetchContext) -> list[RankItem]:
    if not ctx.youtube_api_key:
        raise YouTubeNotConfigured("PARSEHUB_YOUTUBE_API_KEY 未配置")
    url = (
        f"{API_URL}?part=snippet&chart=mostPopular"
        f"&maxResults={min(ctx.limit, 50)}&regionCode={ctx.youtube_region}&key={ctx.youtube_api_key}"
    )
    payload = await fetch_json(url, proxy=ctx.proxy)
    return parse(payload, ctx.limit)
