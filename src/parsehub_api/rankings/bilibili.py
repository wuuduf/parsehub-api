from __future__ import annotations

from typing import Any

from .base import FetchContext, RankItem, fetch_json, https

RANKING_URL = "https://api.bilibili.com/x/web-interface/ranking/v2?rid=0&type=all"
_REFERER = {"Referer": "https://www.bilibili.com/"}
# Originals run up to 2560px and over 1 MB; the largest card on the page is under 480 CSS px wide.
_COVER_SIZE = "@640w_400h_1c.webp"


def parse(payload: Any, limit: int) -> list[RankItem]:
    entries = (payload or {}).get("data", {}).get("list", []) if isinstance(payload, dict) else []
    items: list[RankItem] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        bvid = entry.get("bvid")
        title = entry.get("title")
        if not bvid or not title:
            continue
        owner = entry.get("owner") or {}
        cover = https(entry.get("pic"))
        items.append(
            RankItem(
                platform="bilibili",
                rank=len(items) + 1,
                title=title,
                url=f"https://www.bilibili.com/video/{bvid}",
                cover_url=cover + _COVER_SIZE if cover else None,
                author_name=owner.get("name"),
                author_avatar_url=https(owner.get("face")),
                media_headers=dict(_REFERER),
            )
        )
        if len(items) >= limit:
            break
    return items


async def fetch(ctx: FetchContext) -> list[RankItem]:
    payload = await fetch_json(RANKING_URL, cookie=ctx.cookie, proxy=ctx.proxy)
    return parse(payload, ctx.limit)
