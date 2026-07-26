from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass
from urllib.parse import quote

import httpx
from fastapi import Request
from fastapi.responses import Response, StreamingResponse

from .errors import APIError
from .netguard import guarded_client, open_stream, validate_public_url
from .signing import issue_token, verify_token

__all__ = [
    "MediaGateway",
    "MediaTarget",
    "MediaTokenStore",
    "dump_target",
    "load_target",
    "validate_public_url",
]


@dataclass(frozen=True, slots=True)
class MediaTarget:
    url: str
    filename: str
    headers: dict[str, str]
    proxy: str | None = None


class MediaTokenStore:
    """Signed opaque tokens backed by bounded in-process state.

    Keeping the URL server-side prevents tokens from becoming arbitrary signed proxy URLs.
    A Redis implementation can replace this store without changing the HTTP contract.
    """

    def __init__(self, secret: str, ttl: int, max_items: int = 10_000) -> None:
        self.secret = secret.encode()
        self.ttl = ttl
        self.max_items = max_items
        self._targets: dict[str, tuple[float, MediaTarget]] = {}
        self._lock = asyncio.Lock()

    async def issue(self, target: MediaTarget) -> tuple[str, int]:
        token, token_id, expires = issue_token(self.secret, self.ttl)
        async with self._lock:
            self._purge_locked()
            if len(self._targets) >= self.max_items:
                oldest = min(self._targets, key=lambda key: self._targets[key][0])
                self._targets.pop(oldest, None)
            self._targets[token_id] = (float(expires), target)
        return token, expires

    async def resolve(self, token: str) -> MediaTarget:
        token_id = verify_token(self.secret, token)
        async with self._lock:
            item = self._targets.get(token_id)
            if item is None:
                raise APIError(404, "MEDIA_TOKEN_INVALID", "媒体链接无效")
            return item[1]

    def _purge_locked(self) -> None:
        now = time.time()
        for key, (expires, _) in list(self._targets.items()):
            if expires < now:
                self._targets.pop(key, None)


class MediaGateway:
    def __init__(self, *, timeout: int, max_bytes: int, allow_private: bool = False) -> None:
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.allow_private = allow_private

    async def proxy(self, request: Request, target: MediaTarget) -> Response:
        headers = dict(target.headers)
        for name in ("range", "if-range", "if-none-match", "if-modified-since"):
            if value := request.headers.get(name):
                headers[name] = value
        client = guarded_client(timeout=self.timeout, proxy=target.proxy, allow_private=self.allow_private)
        try:
            upstream = await open_stream(
                client,
                request.method,
                target.url,
                headers=headers,
                allow_private=self.allow_private,
            )
        except httpx.TimeoutException as exc:
            await client.aclose()
            raise APIError(504, "MEDIA_UPSTREAM_TIMEOUT", "媒体服务器响应超时", retryable=True) from exc
        except httpx.HTTPError as exc:
            await client.aclose()
            raise APIError(502, "MEDIA_UPSTREAM_FAILED", "媒体服务器请求失败", retryable=True) from exc
        except APIError:
            await client.aclose()
            raise

        if upstream.status_code >= 400:
            status = upstream.status_code
            await upstream.aclose()
            await client.aclose()
            raise APIError(502, "MEDIA_UPSTREAM_FAILED", f"媒体服务器返回 HTTP {status}", retryable=status >= 500)

        content_length = _integer(upstream.headers.get("content-length"))
        if content_length is not None and content_length > self.max_bytes:
            await upstream.aclose()
            await client.aclose()
            raise APIError(413, "MEDIA_TOO_LARGE", "媒体文件超过服务端限制")

        response_headers = _response_headers(upstream.headers, target.filename)
        if request.method == "HEAD":
            await upstream.aclose()
            await client.aclose()
            return Response(status_code=upstream.status_code, headers=response_headers)

        async def body() -> AsyncIterator[bytes]:
            seen = 0
            try:
                async for chunk in upstream.aiter_raw():
                    seen += len(chunk)
                    if seen > self.max_bytes:
                        break
                    yield chunk
            finally:
                await upstream.aclose()
                await client.aclose()

        return StreamingResponse(body(), status_code=upstream.status_code, headers=response_headers)


def dump_target(target: MediaTarget) -> str:
    return json.dumps(asdict(target), ensure_ascii=False)


def load_target(value: str) -> MediaTarget:
    return MediaTarget(**json.loads(value))


def _integer(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def _response_headers(headers: httpx.Headers, filename: str) -> dict[str, str]:
    allowed = {
        "accept-ranges",
        "cache-control",
        "content-length",
        "content-range",
        "content-type",
        "etag",
        "expires",
        "last-modified",
    }
    result = {key: value for key, value in headers.items() if key.lower() in allowed}
    result["X-Content-Type-Options"] = "nosniff"
    if "content-disposition" not in result:
        ascii_name = (
            "".join(
                character if character.isalnum() or character in ".-_" else "_"
                for character in filename.encode("ascii", "replace").decode()
            )
            or "media.bin"
        )
        utf8_name = quote(re.sub(r'[\r\n"\\/]', "_", filename), safe="")
        result["Content-Disposition"] = f"inline; filename=\"{ascii_name}\"; filename*=UTF-8''{utf8_name}"
    return result
