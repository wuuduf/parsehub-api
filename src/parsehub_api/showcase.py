"""Showcase service: periodically refreshes each enabled platform's hot list and
serves it from an in-memory cache. Per-platform failures are isolated and the
last good result is kept."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field

from parsehub.utils.helpers import SecretCookie

from .admin_store import AdminStore
from .circuit import CircuitBreaker
from .rankings import PLATFORM_LABELS, PROVIDERS, FetchContext, RankItem
from .settings import Settings

logger = logging.getLogger("parsehub_api")

FETCH_TIMEOUT = 20


@dataclass(slots=True)
class PlatformSection:
    platform: str
    label: str
    items: list[RankItem] = field(default_factory=list)
    fetched_at: float | None = None
    ok: bool = False
    error: str | None = None


class ShowcaseService:
    def __init__(
        self,
        *,
        settings: Settings,
        admin_store: AdminStore,
        circuit: CircuitBreaker,
    ) -> None:
        self.settings = settings
        self.admin_store = admin_store
        self.circuit = circuit
        self._sections: dict[str, PlatformSection] = {}
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None

    async def _refresh_platform(self, platform: str, item_limit: int) -> None:
        provider = PROVIDERS.get(platform)
        if provider is None:
            return
        label = PLATFORM_LABELS.get(platform, platform)
        if not await self.circuit.allow(f"showcase:{platform}"):
            return
        try:
            credential = await asyncio.to_thread(self.admin_store.get_credential, platform)
            cookie = None
            if credential.cookie:
                values = SecretCookie(credential.cookie).get_value() or {}
                cookie = "; ".join(f"{k}={v}" for k, v in values.items()) or None
            ctx = FetchContext(
                platform=platform,
                cookie=cookie,
                proxy=credential.proxy,
                limit=item_limit,
                youtube_api_key=self.settings.youtube_api_key,
                youtube_region=self.settings.youtube_region,
            )
            items = await asyncio.wait_for(provider(ctx), timeout=FETCH_TIMEOUT)
        except Exception as exc:  # noqa: BLE001 - isolate per-platform failures
            await self.circuit.failure(f"showcase:{platform}")
            async with self._lock:
                section = self._sections.get(platform) or PlatformSection(platform, label)
                section.ok = False
                section.error = type(exc).__name__
                self._sections[platform] = section
            logger.warning("showcase refresh failed platform=%s error=%s", platform, exc)
            return
        await self.circuit.success(f"showcase:{platform}")
        async with self._lock:
            self._sections[platform] = PlatformSection(
                platform=platform, label=label, items=items, fetched_at=time.time(), ok=True, error=None
            )

    async def refresh_all(self) -> None:
        config = await asyncio.to_thread(self.admin_store.get_showcase_config, list(PLATFORM_LABELS))
        enabled = [(p, c["item_limit"]) for p, c in config.items() if c["enabled"] and p in PROVIDERS]
        await asyncio.gather(*(self._refresh_platform(p, limit) for p, limit in enabled))

    async def snapshot(self) -> list[PlatformSection]:
        config = await asyncio.to_thread(self.admin_store.get_showcase_config, list(PLATFORM_LABELS))
        ordered = sorted(
            (p for p, c in config.items() if c["enabled"] and p in PROVIDERS),
            key=lambda p: config[p]["position"],
        )
        async with self._lock:
            return [self._sections[p] for p in ordered if p in self._sections]

    async def run(self) -> None:
        try:
            await self.refresh_all()
        except Exception:  # noqa: BLE001
            logger.exception("initial showcase refresh failed")
        while True:
            await asyncio.sleep(self.settings.showcase_refresh_interval)
            try:
                await self.refresh_all()
            except Exception:  # noqa: BLE001
                logger.exception("scheduled showcase refresh failed")

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self.run())

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None
