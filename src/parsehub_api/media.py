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
from .metrics import Metrics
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


@dataclass(slots=True)
class MediaFiles:
    primary: MediaTarget
    paired: MediaTarget | None
    qualities: list[MediaTarget]

    @classmethod
    def from_item(cls, item: dict) -> MediaFiles:
        def target(url: str, suffix: str, ext: str, headers: dict) -> MediaTarget:
            return MediaTarget(url, f"{item['id']}{suffix}.{ext}", headers, item.get("_proxy"))

        headers = item.get("_headers", {})
        primary = target(item["url"], "", item.get("extension") or "bin", headers)
        paired = (
            target(item["paired_video_url"], "_live", item.get("paired_video_extension") or "mp4", headers)
            if item.get("paired_video_url")
            else None
        )
        qualities = [
            target(q["url"], "_" + q["id"], q.get("extension") or "mp4", q.get("_headers", headers))
            for q in item.get("qualities", [])
        ]
        return cls(primary, paired, qualities)

    def downloads(self) -> list[MediaTarget]:
        return [self.primary, self.paired] if self.paired else [self.primary]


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
        async with self._lock:
            self._purge_locked()
            return self._issue_locked(target)

    def _issue_locked(self, target: MediaTarget, subject: str | None = None) -> tuple[str, int]:
        token, token_id, expires = issue_token(self.secret, self.ttl, subject)
        self._targets.pop(token_id, None)  # a reissued token moves to the back of the eviction order
        if len(self._targets) >= self.max_items:
            self._targets.pop(next(iter(self._targets)))
        self._targets[token_id] = (float(expires), target)
        return token, expires

    async def issue_many(self, targets: list[MediaTarget]) -> list[str]:
        """Issue tokens for a shared public list; a target keeps its token for ``REUSE_WINDOW``."""
        async with self._lock:
            self._purge_locked()
            return [self._issue_locked(target, dump_target(target))[0] for target in targets]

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
    def __init__(
        self, *, timeout: int, max_bytes: int, allow_private: bool = False, metrics: Metrics | None = None
    ) -> None:
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.metrics = metrics
        self.allow_private = allow_private

    async def proxy(self, request: Request, target: MediaTarget) -> Response:
        headers = {k: v for k, v in target.headers.items() if k.lower() != "accept-encoding"}
        headers["Accept-Encoding"] = "identity"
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
                        if self.metrics:
                            await self.metrics.increment("media_interrupted_total", reason="size_limit")
                        raise RuntimeError("Media size limit exceeded during transfer")
                    yield chunk
            except httpx.HTTPError:
                if self.metrics:
                    await self.metrics.increment("media_interrupted_total", reason="upstream")
                raise RuntimeError("Media transfer interrupted") from None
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
        "content-encoding",
        "content-type",
        "etag",
        "expires",
        "last-modified",
    }
    result = {key: value for key, value in headers.items() if key.lower() in allowed}
    result["X-Content-Type-Options"] = "nosniff"
    disposition = "inline"
    if not _is_media_type(headers.get("content-type")):
        # The proxy serves upstream bytes from this API's own origin, where the web pages keep
        # the user's API key and the admin token in browser storage. Never let an upstream
        # answer render as a document here (HTML, SVG, XML, script, or an untyped body that a
        # browser would sniff): force a download and give it a script-free sandbox.
        result = {key: value for key, value in result.items() if key.lower() != "content-type"}
        result["Content-Type"] = "application/octet-stream"
        result["Content-Security-Policy"] = "default-src 'none'; sandbox"
        disposition = "attachment"
    if "content-disposition" not in result:
        ascii_name = (
            "".join(
                character if character.isalnum() or character in ".-_" else "_"
                for character in filename.encode("ascii", "replace").decode()
            )
            or "media.bin"
        )
        utf8_name = quote(re.sub(r'[\r\n"\\/]', "_", filename), safe="")
        result["Content-Disposition"] = f"{disposition}; filename=\"{ascii_name}\"; filename*=UTF-8''{utf8_name}"
    return result


_SAFE_MEDIA_TYPES = {
    "application/octet-stream",
    "binary/octet-stream",
    "application/mp4",
    "application/vnd.apple.mpegurl",
    "application/x-mpegurl",
}


def _is_media_type(content_type: str | None) -> bool:
    """True for types a browser shows as media or downloads, never runs as a document."""
    if not content_type:
        return False
    mime = content_type.split(";", 1)[0].strip().lower()
    if mime == "image/svg+xml":
        return False
    return mime.startswith(("image/", "video/", "audio/")) or mime in _SAFE_MEDIA_TYPES
