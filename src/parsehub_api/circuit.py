from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass


@dataclass(slots=True)
class CircuitState:
    probe: asyncio.Task | None = None
    failures: int = 0
    opened_at: float | None = None


class CircuitBreaker:
    """Per-platform breaker: after ``threshold`` consecutive failures a platform is
    tripped open for ``cooldown`` seconds, then allowed a single half-open probe."""

    def __init__(self, threshold: int, cooldown: int) -> None:
        self.threshold = threshold
        self.cooldown = cooldown
        self._states: dict[str, CircuitState] = {}
        self._lock = asyncio.Lock()

    async def allow(self, platform: str) -> bool:
        async with self._lock:
            state = self._states.get(platform)
            if state is None or state.opened_at is None:
                return True
            if state.probe is None and time.monotonic() - state.opened_at >= self.cooldown:
                state.probe = asyncio.current_task()
                state.failures = max(0, self.threshold - 1)
                return True
            return False

    async def success(self, platform: str) -> None:
        async with self._lock:
            state = self._states.get(platform)
            if state is None or state.opened_at is None or state.probe is asyncio.current_task():
                self._states[platform] = CircuitState()

    async def failure(self, platform: str) -> None:
        async with self._lock:
            state = self._states.setdefault(platform, CircuitState())
            if state.opened_at is not None and state.probe is not asyncio.current_task():
                return
            state.probe = None
            state.failures += 1
            if state.failures >= self.threshold:
                state.opened_at = time.monotonic()

    async def abandon(self, platform: str) -> None:
        async with self._lock:
            state = self._states.get(platform)
            if state and state.probe is asyncio.current_task():
                state.probe = None

    async def snapshot(self) -> dict[str, str]:
        async with self._lock:
            return {
                platform: "half_open" if state.probe else ("open" if state.opened_at is not None else "closed")
                for platform, state in self._states.items()
            }
