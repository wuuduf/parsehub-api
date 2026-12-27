"""Shared types and helpers for platform hot-list (ranking) providers.

Each provider turns a platform's own "hot list" endpoint into a normalized list
of :class:`RankItem`. Providers keep their pure JSON→RankItem logic in a module
-level ``parse(...)`` function (unit-testable without network) and do the actual
HTTP in ``fetch(ctx)``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import httpx

from parsehub.utils.tls import shared_ssl_context

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


@dataclass(slots=True)
class FetchContext:
    platform: str
    cookie: str | None = None
    proxy: str | None = None
    limit: int = 20
    youtube_api_key: str | None = None
    youtube_region: str = "US"


@dataclass(slots=True)
class RankItem:
    platform: str
    rank: int
    title: str
    url: str
    cover_url: str | None = None
    author_name: str | None = None
    author_avatar_url: str | None = None
    # Headers (e.g. Referer) needed when the media gateway later fetches the cover/avatar.
    media_headers: dict[str, str] = field(default_factory=dict)


def https(url: str | None) -> str | None:
    """Normalize protocol-relative / http image URLs to https."""
    if not url:
        return None
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("http://"):
        return "https://" + url[len("http://") :]
    return url


async def fetch_json(
    url: str,
    *,
    cookie: str | None = None,
    proxy: str | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 15,
) -> object:
    request_headers = {"User-Agent": DEFAULT_UA, "Accept": "application/json, text/plain, */*"}
    if headers:
        request_headers.update(headers)
    if cookie:
        request_headers["Cookie"] = cookie
    async with httpx.AsyncClient(
        timeout=timeout, follow_redirects=not (cookie or headers), proxy=proxy, verify=shared_ssl_context()
    ) as client:
        response = await client.get(url, headers=request_headers)
        response.raise_for_status()
        return response.json()
