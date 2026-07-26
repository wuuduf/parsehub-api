from __future__ import annotations

from typing import Any
from urllib.parse import quote

from .base import DEFAULT_UA, FetchContext, RankItem, fetch_json

# Public web app bearer (same one the tweet parser uses); trends need it + ct0 + cookie.
BEARER = (
    "Bearer AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA"
)
TRENDS_URL = "https://api.x.com/1.1/trends/place.json?id=1"  # id=1 = worldwide (personalised by account)


def _ct0(cookie: str | None) -> str:
    for part in (cookie or "").split(";"):
        key, _, value = part.strip().partition("=")
        if key == "ct0":
            return value
    return ""


def parse(payload: Any, limit: int) -> list[RankItem]:
    if not isinstance(payload, list) or not payload or not isinstance(payload[0], dict):
        return []
    items: list[RankItem] = []
    for trend in payload[0].get("trends", []):
        if not isinstance(trend, dict):
            continue
        name = trend.get("name")
        if not name:
            continue
        url = (
            (trend.get("url") or "")
            .replace("http://twitter.com", "https://x.com")
            .replace("https://twitter.com", "https://x.com")
        )
        if not url.startswith("http"):
            url = "https://x.com/search?q=" + quote(name)
        items.append(RankItem(platform="twitter", rank=len(items) + 1, title=name, url=url))
        if len(items) >= limit:
            break
    return items


async def fetch(ctx: FetchContext) -> list[RankItem]:
    headers = {
        "authorization": BEARER,
        "user-agent": DEFAULT_UA,
        "content-type": "application/json",
        "x-twitter-active-user": "yes",
        "x-twitter-client-language": "en",
    }
    ct0 = _ct0(ctx.cookie)
    if ct0:
        headers["x-csrf-token"] = ct0
    payload = await fetch_json(TRENDS_URL, cookie=ctx.cookie, proxy=ctx.proxy, headers=headers)
    return parse(payload, ctx.limit)
