from __future__ import annotations

import asyncio
import time
from collections import defaultdict, deque


class InMemoryRateLimiter:
    """Sliding-window rate limiter for a single process; identity map is bounded."""

    def __init__(self, requests: int, window: int, max_identities: int = 10_000) -> None:
        self.requests = requests
        self.window = window
        self.max_identities = max_identities
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = asyncio.Lock()

    async def allow(self, identity: str) -> tuple[bool, int]:
        now = time.monotonic()
        threshold = now - self.window
        async with self._lock:
            self._prune_locked(threshold)
            events = self._events[identity]
            while events and events[0] <= threshold:
                events.popleft()
            if len(events) >= self.requests:
                retry_after = max(1, int(self.window - (now - events[0])))
                return False, retry_after
            events.append(now)
            return True, 0

    def _prune_locked(self, threshold: float) -> None:
        if len(self._events) <= self.max_identities:
            return
        for key in [key for key, events in self._events.items() if not events or events[-1] <= threshold]:
            del self._events[key]
        # Under a burst of distinct fresh identities, evict the oldest so the map stays bounded.
        while len(self._events) > self.max_identities:
            oldest = min(self._events, key=lambda key: self._events[key][-1])
            del self._events[oldest]


class AuthFailureGuard:
    """Slows down credential brute force by locking out an origin after repeated auth failures."""

    def __init__(self, max_failures: int = 20, window: int = 300, max_origins: int = 10_000) -> None:
        self.max_failures = max_failures
        self.window = window
        self.max_origins = max_origins
        self._failures: dict[str, deque[float]] = defaultdict(deque)
        self._lock = asyncio.Lock()

    async def blocked(self, origin: str) -> tuple[bool, int]:
        now = time.monotonic()
        async with self._lock:
            failures = self._failures.get(origin)
            if failures is None:
                return False, 0
            while failures and failures[0] <= now - self.window:
                failures.popleft()
            if not failures:
                del self._failures[origin]
                return False, 0
            if len(failures) >= self.max_failures:
                return True, max(1, int(self.window - (now - failures[0])))
            return False, 0

    async def record_failure(self, origin: str) -> None:
        now = time.monotonic()
        async with self._lock:
            if origin not in self._failures and len(self._failures) >= self.max_origins:
                threshold = now - self.window
                for key in [key for key, events in self._failures.items() if not events or events[-1] <= threshold]:
                    del self._failures[key]
                # Hard cap even under a burst of distinct fresh origins: evict the
                # least-recently-active entries so memory stays bounded.
                while len(self._failures) >= self.max_origins:
                    oldest = min(self._failures, key=lambda key: self._failures[key][-1])
                    del self._failures[oldest]
            self._failures[origin].append(now)

    async def reset(self, origin: str) -> None:
        async with self._lock:
            self._failures.pop(origin, None)
