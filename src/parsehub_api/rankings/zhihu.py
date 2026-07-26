from __future__ import annotations

from typing import Any

from .base import FetchContext, RankItem, fetch_json, https

HOTLIST_URL = "https://www.zhihu.com/api/v3/feed/topstory/hot-lists/total?limit=50&desktop=true"
_HEADERS = {"Referer": "https://www.zhihu.com/hot"}
_MEDIA_REFERER = {"Referer": "https://www.zhihu.com/"}


def _web_url(api_url: str, target: dict[str, Any]) -> str:
    url = (api_url or "").replace("api.zhihu.com", "www.zhihu.com").replace("/questions/", "/question/")
    if url.startswith("http"):
        return url
    tid = target.get("id")
    return f"https://www.zhihu.com/question/{tid}" if tid else "https://www.zhihu.com/hot"


def parse(payload: Any, limit: int) -> list[RankItem]:
    data = (payload or {}).get("data", []) if isinstance(payload, dict) else []
    items: list[RankItem] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        target = entry.get("target") or {}
        title = target.get("title")
        if not title:
            continue
        children = entry.get("children") or []
        cover = None
        for child in children:
            if isinstance(child, dict) and child.get("thumbnail"):
                cover = child["thumbnail"]
                break
        author = target.get("author") or {}
        items.append(
            RankItem(
                platform="zhihu",
                rank=len(items) + 1,
                title=title,
                url=_web_url(target.get("url", ""), target),
                cover_url=https(cover),
                author_name=author.get("name") or None,
                author_avatar_url=https(author.get("avatar_url")),
                media_headers=dict(_MEDIA_REFERER),
            )
        )
        if len(items) >= limit:
            break
    return items


async def fetch(ctx: FetchContext) -> list[RankItem]:
    payload = await fetch_json(HOTLIST_URL, cookie=ctx.cookie, proxy=ctx.proxy, headers=_HEADERS)
    return parse(payload, ctx.limit)
