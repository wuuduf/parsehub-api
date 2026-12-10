from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from dataclasses import dataclass, field

_BOUNDS = (0.1, 0.5, 1, 5, 15, 30, 60)


@dataclass
class _Histogram:
    buckets: list[int] = field(default_factory=lambda: [0] * len(_BOUNDS))
    count: int = 0
    total: float = 0


class Metrics:
    def __init__(self) -> None:
        self._histograms: dict[str, dict[str, _Histogram]] = defaultdict(lambda: defaultdict(_Histogram))
        self.started_at = time.time()
        self._counters: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)
        self._lock = asyncio.Lock()

    async def increment(self, name: str, **labels: str) -> None:
        key = (name, tuple(sorted(labels.items())))
        async with self._lock:
            self._counters[key] += 1

    async def observe(self, name: str, seconds: float, platform: str) -> None:
        async with self._lock:
            sample = self._histograms[name][platform]
            sample.count += 1
            sample.total += seconds
            for index, bound in enumerate(_BOUNDS):
                if seconds <= bound:
                    sample.buckets[index] += 1

    async def render(self) -> str:
        lines = [f"parsehub_uptime_seconds {int(time.time() - self.started_at)}"]
        async with self._lock:
            for name, platforms in sorted(self._histograms.items()):
                lines.append(f"# TYPE parsehub_{name} histogram")
                for platform, sample in sorted(platforms.items()):
                    label = f'platform="{_escape(platform)}"'
                    for bound, count in zip(_BOUNDS, sample.buckets, strict=True):
                        lines.append(f'parsehub_{name}_bucket{{{label},le="{bound}"}} {count}')
                    lines.append(f'parsehub_{name}_bucket{{{label},le="+Inf"}} {sample.count}')
                    lines.append(f"parsehub_{name}_count{{{label}}} {sample.count}")
                    lines.append(f"parsehub_{name}_sum{{{label}}} {sample.total}")
            for (name, labels), value in sorted(self._counters.items()):
                label_text = ",".join(f'{key}="{_escape(item)}"' for key, item in labels)
                suffix = f"{{{label_text}}}" if label_text else ""
                lines.append(f"parsehub_{name}{suffix} {value}")
        return "\n".join(lines) + "\n"


class DailyQuota:
    def __init__(self, limit: int, max_identities: int = 50_000) -> None:
        self.limit = limit
        self.max_identities = max_identities
        # identity -> (day, count); one entry per identity, rewritten each new day.
        self._usage: dict[str, tuple[str, int]] = {}
        self._lock = asyncio.Lock()

    async def consume(self, identity: str, limit: int | None = None) -> tuple[bool, int]:
        effective_limit = limit or self.limit
        day = time.strftime("%Y-%m-%d", time.gmtime())
        async with self._lock:
            self._prune_locked(day)
            stored_day, current = self._usage.get(identity, (day, 0))
            if stored_day != day:
                current = 0
            if current >= effective_limit:
                self._usage[identity] = (day, current)
                return False, 0
            current += 1
            self._usage[identity] = (day, current)
            return True, effective_limit - current

    def _prune_locked(self, today: str) -> None:
        # Drop stale (previous-day) entries; if still over budget, evict arbitrary entries.
        if len(self._usage) < self.max_identities:
            return
        for key in [key for key, (day, _) in self._usage.items() if day != today]:
            del self._usage[key]
        while len(self._usage) >= self.max_identities:
            self._usage.pop(next(iter(self._usage)))


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
