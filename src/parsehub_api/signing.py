"""Shared HMAC token signing for media proxy tokens.

Both the in-process (:class:`~parsehub_api.media.MediaTokenStore`) and Redis
(:class:`~parsehub_api.distributed.RedisMediaTokenStore`) backends issue the
same opaque token shape — ``<token_id>.<expires>.<signature>`` — and only
differ in where the target URL is stored. Keeping the sign/verify logic here
means there is one implementation to audit.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
import uuid

from .errors import APIError

# Repeat issues of one subject inside this many seconds return the same token.
REUSE_WINDOW = 900


def b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def issue_token(secret: bytes, ttl: int, subject: str | None = None) -> tuple[str, str, int]:
    """Mint a signed token. Returns ``(token, token_id, expires_epoch)``.

    With a ``subject`` the token is reproducible: the same subject gets the same token for the rest
    of the current ``REUSE_WINDOW``, so the URL built from it stays cacheable by browsers. It is
    valid for at least ``ttl`` and at most ``ttl + REUSE_WINDOW`` seconds. The id is keyed with the
    secret, so it neither reveals the subject nor lets anyone predict it.
    """
    now = int(time.time())
    if subject is None:
        expires = now + ttl
        token_id = uuid.uuid4().hex
    else:
        expires = (now // REUSE_WINDOW + 1) * REUSE_WINDOW + ttl
        token_id = hmac.new(secret, f"media-id\0{expires}\0{subject}".encode(), hashlib.sha256).hexdigest()[:32]
    payload = f"{token_id}.{expires}"
    signature = b64(hmac.new(secret, payload.encode(), hashlib.sha256).digest())
    return f"{payload}.{signature}", token_id, expires


def verify_token(secret: bytes, token: str) -> str:
    """Validate signature and expiry; return the ``token_id`` or raise ``APIError``."""
    try:
        token_id, expires_text, signature = token.split(".", 2)
        expires = int(expires_text)
    except (ValueError, TypeError) as exc:
        raise APIError(404, "MEDIA_TOKEN_INVALID", "媒体链接无效") from exc
    payload = f"{token_id}.{expires}"
    expected = b64(hmac.new(secret, payload.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(signature, expected) or expires < int(time.time()):
        raise APIError(410, "MEDIA_TOKEN_EXPIRED", "媒体链接已失效")
    return token_id
