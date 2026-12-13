from __future__ import annotations

import asyncio
import hashlib
import hmac
from typing import NoReturn

from fastapi import Request

from .errors import APIError


def _same_secret(supplied: str, expected: str) -> bool:
    """Constant-time comparison that also accepts non-ASCII input.

    ``secrets.compare_digest`` raises ``TypeError`` for ``str`` values with
    non-ASCII characters, which turned a junk header into a 500 and skipped
    the failed-auth counter. Comparing UTF-8 bytes avoids both.
    """
    return hmac.compare_digest(supplied.encode("utf-8", "surrogateescape"), expected.encode("utf-8", "surrogateescape"))


def _client_origin(request: Request) -> str:
    return request.client.host if request.client else "unknown"


async def _guard_before_auth(request: Request) -> str:
    origin = _client_origin(request)
    blocked, retry_after = await request.app.state.auth_guard.blocked(origin)
    if blocked:
        raise APIError(
            429,
            "AUTH_LOCKED",
            "认证失败次数过多，请稍后重试",
            retryable=True,
            details={"retry_after": retry_after},
        )
    return origin


async def _reject(request: Request, origin: str, error: APIError) -> NoReturn:
    await request.app.state.auth_guard.record_failure(origin)
    raise error


async def authorize(request: Request) -> str:
    settings = request.app.state.settings
    admin_store = request.app.state.admin_store
    if not settings.api_keys and not await asyncio.to_thread(admin_store.list_api_keys):
        raise APIError(503, "AUTH_NOT_CONFIGURED", "服务端尚未配置 API Key")

    origin = await _guard_before_auth(request)
    authorization = request.headers.get("Authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        await _reject(request, origin, APIError(401, "UNAUTHORIZED", "缺少有效的 Bearer API Key"))
    principal = await asyncio.to_thread(admin_store.authenticate_api_key, token)
    static_key = any(_same_secret(token, key) for key in settings.api_keys)
    if principal is None and not static_key:
        await _reject(request, origin, APIError(401, "UNAUTHORIZED", "缺少有效的 Bearer API Key"))
    await request.app.state.auth_guard.reset(origin)

    allowed, retry_after = await request.app.state.rate_limiter.allow(token)
    if not allowed:
        raise APIError(
            429,
            "RATE_LIMITED",
            "请求过于频繁，请稍后重试",
            retryable=True,
            details={"retry_after": retry_after},
        )
    identity = principal.identity if principal else hashlib.sha256(token.encode()).hexdigest()[:16]
    quota_limit = principal.daily_quota if principal else None
    request.state.identity = identity
    request.state.quota_limit = quota_limit
    return identity


async def authorize_work(request: Request) -> str:
    identity = await authorize(request)
    quota_allowed, remaining = await request.app.state.daily_quota.consume(identity, request.state.quota_limit)
    if not quota_allowed:
        raise APIError(429, "DAILY_QUOTA_EXCEEDED", "今日请求额度已用完", details={"remaining": 0})
    request.state.identity = identity
    request.state.quota_remaining = remaining
    return identity


async def authorize_admin(request: Request) -> None:
    configured = request.app.state.settings.admin_token
    if not configured:
        raise APIError(503, "ADMIN_NOT_CONFIGURED", "服务端尚未配置管理员密钥")
    origin = await _guard_before_auth(request)
    supplied = request.headers.get("X-Admin-Token", "")
    if not supplied or not _same_secret(supplied, configured):
        await _reject(request, origin, APIError(401, "ADMIN_UNAUTHORIZED", "管理员认证失败"))
    await request.app.state.auth_guard.reset(origin)
