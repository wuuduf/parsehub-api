from __future__ import annotations

from typing import Any
from urllib.parse import quote

from .base import FetchContext, RankItem, fetch_json

HOTSEARCH_URL = "https://weibo.com/ajax/side/hotSearch"
_HEADERS = {"Referer": "https://weibo.com/"}


def parse(payload: Any, limit: int) -> list[RankItem]:
    realtime = (payload or {}).get("data", {}).get("realtime", []) if isinstance(payload, dict) else []
    items: list[RankItem] = []
    for entry in realtime:
        if not isinstance(entry, dict):
            continue
        if entry.get("is_ad") or entry.get("is_gov"):
            continue
        word = entry.get("word")
        if not word:
            continue
        query = entry.get("word_scheme") or f"#{word}#"
        items.append(
            RankItem(
                platform="weibo",
                rank=len(items) + 1,
                title=word,
                url="https://s.weibo.com/weibo?q=" + quote(query),
                # Hot search entries have no post cover/author → the UI falls back to the platform icon.
            )
        )
        if len(items) >= limit:
            break
    return items


async def fetch(ctx: FetchContext) -> list[RankItem]:
    payload = await fetch_json(HOTSEARCH_URL, cookie=ctx.cookie, proxy=ctx.proxy, headers=_HEADERS)
    return parse(payload, ctx.limit)
