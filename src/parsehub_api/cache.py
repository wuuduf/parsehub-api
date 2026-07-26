from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any, Protocol


class CacheProtocol(Protocol):
    ttl: int

    async def get(self, key: str) -> Any | None: ...

    async def set(self, key: str, value: Any) -> None: ...

    async def clear(self) -> None: ...


@dataclass(slots=True)
class CacheEntry:
    value: Any
    expires_at: float


class TTLCache:
    """In-process TTL cache with a hard item cap (evicts expired first, then oldest)."""

    def __init__(self, ttl: int, max_items: int = 4096) -> None:
        self.ttl = ttl
        self.max_items = max_items
        self._items: dict[str, CacheEntry] = {}
        self._lock = asyncio.Lock()

    async def get(self, key: str) -> Any | None:
        now = time.monotonic()
        async with self._lock:
            entry = self._items.get(key)
            if entry is None:
                return None
            if entry.expires_at <= now:
                self._items.pop(key, None)
                return None
            return entry.value

    async def set(self, key: str, value: Any) -> None:
        now = time.monotonic()
        async with self._lock:
            if len(self._items) >= self.max_items:
                for expired in [key for key, entry in self._items.items() if entry.expires_at <= now]:
                    self._items.pop(expired, None)
            if len(self._items) >= self.max_items:
                oldest = min(self._items, key=lambda item: self._items[item].expires_at)
                self._items.pop(oldest, None)
            self._items[key] = CacheEntry(value=value, expires_at=now + self.ttl)

    async def clear(self) -> None:
        async with self._lock:
            self._items.clear()
