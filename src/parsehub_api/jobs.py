from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import tempfile
import time
import zipfile
from collections.abc import Awaitable, Iterable
from pathlib import Path
from typing import Protocol

from .errors import APIError
from .job_store import DownloadJob, JobStore
from .media import MediaTarget
from .netguard import guarded_client, open_stream

logger = logging.getLogger(__name__)


class ArtifactStore(Protocol):
    def key_for(self, job_id: str) -> str: ...
    async def upload(self, job_id: str, path: Path) -> str: ...
    async def download_url(self, key: str, expires: int = 600) -> str: ...
    async def delete(self, key: str) -> None: ...


async def _finish_io[T](operation: Awaitable[T]) -> T:
    """A thread performing ZIP or S3 I/O must finish before its files can be removed."""
    task = asyncio.ensure_future(operation)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


class JobManager:
    def __init__(
        self,
        *,
        ttl: int,
        max_files: int,
        max_bytes: int,
        max_concurrent: int,
        allow_private: bool,
        timeout: int = 60,
        chunk_size: int = 64 * 1024,
        artifact_store: ArtifactStore | None = None,
        directory: str | None = None,
        secret: str = "",
        disk_budget: int = 10 * 1024**3,
        max_pending: int = 32,
    ) -> None:
        self.ttl = ttl
        self.max_files = max_files
        self.max_bytes = max_bytes
        self.max_concurrent = max_concurrent
        self.max_pending = max_pending
        self.disk_budget = disk_budget
        self.allow_private = allow_private
        self.timeout = timeout
        self.chunk_size = chunk_size
        self.artifact_store = artifact_store
        self.temporary = directory is None
        self.root = Path(directory) if directory else Path(tempfile.mkdtemp(prefix="parsehub-jobs-"))
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.store = JobStore(self.root, secret)
        self.active: dict[str, asyncio.Task[None]] = {}
        self.remote_cleaner: asyncio.Task[None] | None = None
        self.cleaner: asyncio.Task[None] | None = None
        self.worker: asyncio.Task[None] | None = None
        self.wake = asyncio.Event()

    def start(self) -> None:
        if self.worker is None:
            self.worker = asyncio.create_task(self._work())

    async def create(self, owner: str, targets: list[MediaTarget]) -> DownloadJob:
        if not targets or len(targets) > self.max_files:
            raise APIError(422, "JOB_FILE_LIMIT", f"任务媒体数量必须在 1 到 {self.max_files} 之间")
        job = await self.store.create(owner, targets, self.max_pending + self.max_concurrent)
        self.start()
        self.wake.set()
        return job

    async def get(self, job_id: str, owner: str) -> DownloadJob:
        return await self.store.get(job_id, owner)

    async def cancel(self, job_id: str, owner: str) -> DownloadJob:
        job = await self.store.cancel(job_id, owner)
        self.wake.set()
        return job

    async def download_url(self, job: DownloadJob) -> str | None:
        if job.artifact_key and self.artifact_store:
            return await self.artifact_store.download_url(job.artifact_key)
        return None

    async def gauges(self) -> dict[str, int]:
        gauges = await self.store.gauges()
        gauges["job_staged_bytes"] = await asyncio.to_thread(_spool_bytes, self.root)
        return gauges

    async def _work(self) -> None:
        while True:
            self.wake.clear()
            try:
                if await self.store.claim_worker():
                    await self._tick()
            except Exception as exc:
                logger.error("Job worker iteration failed type=%s", type(exc).__name__)
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=1)
            except TimeoutError:
                pass

    async def _tick(self) -> None:
        for key, task in list(self.active.items()):
            if task.done():
                if not task.cancelled() and task.exception() is not None:
                    # Keep the slot until the catalog acknowledges the terminal state.
                    await self.store.fail(key, "打包失败，请稍后重试")
                del self.active[key]
            elif await self.store.is_cancelled(key):
                if not task.cancelling():
                    task.cancel()

        await self.store.expire(time.time() - self.ttl)
        if self.cleaner is None or self.cleaner.done():
            self.cleaner = asyncio.create_task(self._reap(remote=False))
        if self.artifact_store and (self.remote_cleaner is None or self.remote_cleaner.done()):
            self.remote_cleaner = asyncio.create_task(self._reap(remote=True))

        count = self.max_concurrent - len(self.active)
        if count <= 0 or not (pending := await self.store.pending(count)):
            return
        retained, cleanup = await self.store.local_space()
        reclaimable = await asyncio.to_thread(
            _file_bytes, [self.root / key for key in cleanup if key not in self.active]
        )
        free = shutil.disk_usage(self.root).free
        # ZIP_STORED has bounded per-file overhead. Reserve both source and output.
        reserve = 2 * self.max_bytes + self.max_files * 2048 + 65536
        for key, targets in pending:
            if key in self.active:
                continue
            running_budget = len(self.active) * reserve
            if min(self.disk_budget - retained - reclaimable, free) - running_budget < reserve:
                if self.active or (reclaimable and min(self.disk_budget - retained, free + reclaimable) >= reserve):
                    break
                await self.store.fail(key, "打包暂存空间不足")
                continue
            self.active[key] = asyncio.create_task(self._run(key, targets))

    async def _reap(self, *, remote: bool) -> None:
        try:
            await self._clean_batches(remote)
        except Exception as exc:
            logger.warning("Job cleanup scan deferred type=%s", type(exc).__name__)

    async def _clean_batches(self, remote: bool) -> None:
        after = ""
        while batch := await self.store.cleanup_batch(after, remote=remote):
            for key, artifact in batch:
                after = key
                if key in self.active:
                    continue
                try:
                    if remote:
                        if artifact and self.artifact_store:
                            await _finish_io(self.artifact_store.delete(artifact))
                        await self.store.finish_cleanup(key)
                    else:
                        path = self.root / key
                        if path.exists():
                            await _finish_io(asyncio.to_thread(shutil.rmtree, path))
                        if artifact:
                            await self.store.queue_remote_delete(key)
                        else:
                            await self.store.finish_cleanup(key)
                    self.wake.set()
                except Exception as exc:
                    logger.warning("Job cleanup deferred job=%s type=%s", key, type(exc).__name__)

    async def _run(self, key: str, sealed: bytes) -> None:
        directory = self.root / key
        files = directory / "files"
        try:
            if not await self.store.start_job(key):
                return
            # A previous worker may have stopped midway through this job.
            if directory.exists():
                await _finish_io(asyncio.to_thread(shutil.rmtree, directory))
            files.mkdir(parents=True)
            targets = [MediaTarget(**v) for v in json.loads(self.store.cipher.decrypt(sealed))]
            total = 0
            async with asyncio.timeout(self.ttl):
                for i, target in enumerate(targets, 1):
                    filename = Path(target.filename).name.lstrip(".") or f"media_{i}.bin"
                    total = await self._download(key, target, files / filename, total)
                    await self.store.progress(key, total, i)
                output = directory / "media.zip"
                await _finish_io(asyncio.to_thread(_zip_directory, files, output))
                await _finish_io(asyncio.to_thread(shutil.rmtree, files))
                size = output.stat().st_size
                if self.artifact_store:
                    await self.store.set_artifact(key, self.artifact_store.key_for(key))
                    await _finish_io(self.artifact_store.upload(key, output))
                    await _finish_io(asyncio.to_thread(shutil.rmtree, directory))
                    size = 0
                await self.store.succeed(key, size)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self.store.fail(key, exc.message if isinstance(exc, APIError) else "打包失败，请稍后重试")
            logger.warning("Job failed job=%s type=%s", key, type(exc).__name__)
        finally:
            self.wake.set()

    async def _download(self, key: str, target: MediaTarget, path: Path, total: int) -> int:
        async with guarded_client(timeout=self.timeout, proxy=target.proxy, allow_private=self.allow_private) as client:
            response = await open_stream(
                client, "GET", target.url, headers=target.headers, allow_private=self.allow_private
            )
            try:
                response.raise_for_status()
                length = response.headers.get("content-length", "")
                if length.isdecimal() and int(length) + total > self.max_bytes:
                    raise APIError(413, "JOB_SIZE_LIMIT", "任务下载大小超过限制")
                with path.open("wb") as handle:
                    last_report = time.monotonic()
                    async for chunk in response.aiter_bytes(self.chunk_size):
                        total += len(chunk)
                        if total > self.max_bytes:
                            raise APIError(413, "JOB_SIZE_LIMIT", "任务下载大小超过限制")
                        await _finish_io(asyncio.to_thread(handle.write, chunk))
                        if time.monotonic() - last_report >= 1:
                            await self.store.progress(key, total)
                            last_report = time.monotonic()
            finally:
                await response.aclose()
        return total

    async def close(self) -> None:
        if self.worker:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
        tasks = list(self.active.values())
        if self.cleaner is not None:
            tasks.append(self.cleaner)
        if self.remote_cleaner is not None:
            tasks.append(self.remote_cleaner)
        for task in tasks:
            if not task.cancelling():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        try:
            if self.temporary and self.artifact_store:
                for artifact in await self.store.artifacts():
                    await self.artifact_store.delete(artifact)
        finally:
            await self.store.close()
        if self.temporary:
            await asyncio.to_thread(shutil.rmtree, self.root, True)


def _spool_bytes(root: Path) -> int:
    return _file_bytes(root.glob("job_*"))


def _file_bytes(jobs: Iterable[Path]) -> int:
    total = 0
    for job in jobs:
        for directory, _, files in os.walk(job):
            for name in files:
                try:
                    total += (Path(directory) / name).stat().st_size
                except FileNotFoundError:
                    pass  # The worker removed the file during this scrape.
    return total


def _zip_directory(source: Path, output: Path) -> None:
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        for path in sorted(source.iterdir()):
            archive.write(path, path.name)
