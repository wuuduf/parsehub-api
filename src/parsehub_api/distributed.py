from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from redis.asyncio import Redis

from .errors import APIError
from .media import MediaTarget, dump_target, load_target
from .signing import issue_token, verify_token


class RedisTTLCache:
    def __init__(self, redis: Redis, ttl: int) -> None:
        self.redis = redis
        self.ttl = ttl

    async def get(self, key: str) -> Any | None:
        value = await self.redis.get(f"parsehub:cache:{key}")
        return json.loads(value) if value else None

    async def set(self, key: str, value: Any) -> None:
        await self.redis.set(f"parsehub:cache:{key}", json.dumps(value, ensure_ascii=False), ex=self.ttl)

    async def clear(self) -> None:
        keys = [key async for key in self.redis.scan_iter("parsehub:cache:*")]
        if keys:
            await self.redis.delete(*keys)


class RedisMediaTokenStore:
    def __init__(self, redis: Redis, secret: str, ttl: int) -> None:
        self.redis = redis
        self.secret = secret.encode()
        self.ttl = ttl

    async def issue(self, target: MediaTarget) -> tuple[str, int]:
        token, token_id, expires = issue_token(self.secret, self.ttl)
        await self.redis.set(f"parsehub:media:{token_id}", dump_target(target), ex=self.ttl)
        return token, expires

    async def issue_many(self, targets: list[MediaTarget]) -> list[str]:
        """Issue tokens for a shared public list; a target keeps its token for ``REUSE_WINDOW``."""
        tokens = []
        now = int(time.time())
        async with self.redis.pipeline(transaction=False) as pipe:
            for target in targets:
                value = dump_target(target)
                token, token_id, expires = issue_token(self.secret, self.ttl, value)
                pipe.set(f"parsehub:media:{token_id}", value, ex=expires - now)
                tokens.append(token)
            if tokens:
                await pipe.execute()
        return tokens

    async def resolve(self, token: str) -> MediaTarget:
        token_id = verify_token(self.secret, token)
        value = await self.redis.get(f"parsehub:media:{token_id}")
        if not value:
            raise APIError(404, "MEDIA_TOKEN_INVALID", "媒体链接无效")
        if isinstance(value, bytes):
            value = value.decode()
        return load_target(value)


# Atomic "increment and set TTL on first hit" — avoids a persistent key if the
# process dies between INCR and EXPIRE (which would DoS that identity forever).
_INCR_EXPIRE_LUA = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
    redis.call('EXPIRE', KEYS[1], ARGV[1])
end
return current
"""


class RedisRateLimiter:
    def __init__(self, redis: Redis, requests: int, window: int) -> None:
        self.redis = redis
        self.requests = requests
        self.window = window
        self._incr_expire = redis.register_script(_INCR_EXPIRE_LUA)

    async def allow(self, identity: str) -> tuple[bool, int]:
        bucket = int(time.time()) // self.window
        key = f"parsehub:rate:{hashlib.sha256(identity.encode()).hexdigest()}:{bucket}"
        count = int(await self._incr_expire(keys=[key], args=[self.window + 1]))
        return count <= self.requests, self.window if count > self.requests else 0


class RedisDailyQuota:
    QUOTA_TTL = 172800

    def __init__(self, redis: Redis, limit: int) -> None:
        self.redis = redis
        self.limit = limit
        self._incr_expire = redis.register_script(_INCR_EXPIRE_LUA)

    async def consume(self, identity: str, limit: int | None = None) -> tuple[bool, int]:
        effective_limit = limit or self.limit
        day = time.strftime("%Y-%m-%d", time.gmtime())
        key = f"parsehub:quota:{identity}:{day}"
        count = int(await self._incr_expire(keys=[key], args=[self.QUOTA_TTL]))
        return count <= effective_limit, max(0, effective_limit - count)
