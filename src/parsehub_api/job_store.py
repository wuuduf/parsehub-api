"""Durable job catalog shared by web processes on the same spool volume."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import secrets
import sqlite3
import time
import uuid
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from functools import cached_property, partial, wraps
from pathlib import Path
from typing import Concatenate

from cryptography.fernet import Fernet

from .errors import APIError
from .media import MediaTarget


@dataclass(slots=True)
class DownloadJob:
    id: str
    owner: str
    status: str
    created_at: float
    updated_at: float
    completed_files: int
    total_files: int
    downloaded_bytes: int
    error: str | None
    artifact_key: str | None
    output_path: Path | None

    def public(self) -> dict:
        return {
            k: getattr(self, k)
            for k in (
                "id",
                "status",
                "created_at",
                "updated_at",
                "completed_files",
                "total_files",
                "downloaded_bytes",
                "error",
            )
        } | {"download_ready": self.status == "succeeded"}


def _serialized[**P, R](
    method: Callable[Concatenate[JobStore, P], R],
) -> Callable[Concatenate[JobStore, P], Awaitable[R]]:
    @wraps(method)
    async def execute(store: JobStore, /, *args: P.args, **kwargs: P.kwargs) -> R:
        return await asyncio.get_running_loop().run_in_executor(
            store._executor, partial(method, store, *args, **kwargs)
        )

    return execute


class JobStore:
    """All mutations are short transactions. Only the elected worker writes files."""

    def __init__(self, root: Path, secret: str) -> None:
        self.root = root
        self.cipher = Fernet(base64.urlsafe_b64encode(hashlib.sha256(("job-targets:" + secret).encode()).digest()))
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="job-store")

    @cached_property
    def _db(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.root / "catalog.db", isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL,
                updated_at REAL NOT NULL, completed_files INTEGER DEFAULT 0, total_files INTEGER NOT NULL,
                downloaded_bytes INTEGER DEFAULT 0, error TEXT, artifact_key TEXT,
                targets BLOB, stored_bytes INTEGER DEFAULT 0, needs_cleanup INTEGER DEFAULT 0,
                ticket TEXT, ticket_expires REAL
            );
            CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, created_at);
            CREATE TABLE IF NOT EXISTS job_tickets (
                digest TEXT PRIMARY KEY, job_id TEXT NOT NULL, expires REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS job_ticket_expiry ON job_tickets(expires);
        """)
        return db

    @cached_property
    def _election(self) -> sqlite3.Connection:
        # This separate database holds only the process-lifetime election lock.
        return sqlite3.connect(self.root / "worker.lock", timeout=0, isolation_level=None)

    @_serialized
    def claim_worker(self) -> bool:
        if self._election.in_transaction:
            return True
        try:
            self._election.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                return False
            raise
        try:
            self._db.execute(
                "UPDATE jobs SET status='queued', needs_cleanup=1, completed_files=0, downloaded_bytes=0 "
                "WHERE status='running'"
            )
        except BaseException:
            self._election.rollback()
            raise
        return True

    @_serialized
    def create(self, owner: str, targets: list[MediaTarget], capacity: int) -> DownloadJob:
        key = "job_" + uuid.uuid4().hex
        now = time.time()
        sealed = self.cipher.encrypt(json.dumps([asdict(t) for t in targets]).encode())
        inserted = self._db.execute(
            """
            INSERT INTO jobs(id,owner,status,created_at,updated_at,total_files,targets)
            SELECT ?,?,'queued',?,?,?,? WHERE
            (SELECT COUNT(*) FROM jobs WHERE status IN ('running','queued')) < ?
        """,
            (key, owner, now, now, len(targets), sealed, capacity),
        )
        if not inserted.rowcount:
            raise APIError(503, "JOB_QUEUE_FULL", "打包队列已满，请稍后重试", retryable=True)
        return self._get(key, owner)

    @_serialized
    def get(self, job_id: str, owner: str) -> DownloadJob:
        return self._get(job_id, owner)

    def _get(self, job_id: str, owner: str) -> DownloadJob:
        row = self._db.execute(
            """SELECT id,owner,status,created_at,updated_at,completed_files,total_files,
            downloaded_bytes,error,artifact_key FROM jobs WHERE id=? AND owner=? AND status!='expired'""",
            (job_id, owner),
        ).fetchone()
        if row is None:
            raise APIError(404, "JOB_NOT_FOUND", "任务不存在")
        path = self.root / job_id / "media.zip" if row["status"] == "succeeded" and not row["artifact_key"] else None
        return DownloadJob(**dict(row), output_path=path)

    @_serialized
    def cancel(self, job_id: str, owner: str) -> DownloadJob:
        self._db.execute(
            """UPDATE jobs SET status='cancelled',updated_at=?,targets=NULL,ticket=NULL,needs_cleanup=1
            WHERE id=? AND owner=? AND status IN ('queued','running','succeeded')""",
            (time.time(), job_id, owner),
        )
        return self._get(job_id, owner)

    @_serialized
    def ticket(self, job_id: str, owner: str) -> str:
        job = self._get(job_id, owner)
        if job.status != "succeeded":
            raise APIError(409, "JOB_NOT_READY", "任务尚未完成", retryable=True)
        token = secrets.token_urlsafe(32)
        self._db.execute(
            "INSERT INTO job_tickets(digest,expires,job_id) VALUES (?,?,?)",
            (hashlib.sha256(token.encode()).hexdigest(), time.time() + 120, job_id),
        )
        return token

    @_serialized
    def ticket_owner(self, job_id: str, token: str) -> str:
        row = self._db.execute(
            """SELECT owner FROM jobs WHERE id=:id AND status='succeeded' AND (
                EXISTS (SELECT 1 FROM job_tickets WHERE digest=:digest AND job_id=:id AND expires>:now)
                OR (ticket=:digest AND ticket_expires>:now))""",
            {"id": job_id, "digest": hashlib.sha256(token.encode()).hexdigest(), "now": time.time()},
        ).fetchone()
        if row is None:
            raise APIError(401, "UNAUTHORIZED", "下载凭据已失效")
        return str(row[0])

    @_serialized
    def gauges(self) -> dict[str, int]:
        queued, retained, progress = self._db.execute("""SELECT
            COUNT(CASE WHEN status='queued' THEN 1 END), COALESCE(SUM(stored_bytes),0),
            COALESCE(SUM(CASE WHEN status='running' THEN downloaded_bytes ELSE 0 END),0) FROM jobs""").fetchone()
        return {"jobs_queued": queued, "job_downloaded_bytes": progress, "job_artifact_bytes": retained}

    @_serialized
    def is_cancelled(self, key: str) -> bool:
        return bool(self._db.execute("SELECT 1 FROM jobs WHERE id=? AND status='cancelled'", (key,)).fetchone())

    @_serialized
    def expire(self, cutoff: float) -> None:
        self._db.execute("DELETE FROM job_tickets WHERE expires<=?", (time.time(),))
        self._db.execute(
            """UPDATE jobs SET status='expired',needs_cleanup=MAX(1,needs_cleanup)
               WHERE status IN ('succeeded','cancelled','failed') AND updated_at < ?""",
            (cutoff,),
        )

    @_serialized
    def cleanup_batch(self, after: str, *, remote: bool = False) -> list[tuple[str, str | None]]:
        return [
            (r[0], r[1])
            for r in self._db.execute(
                "SELECT id,artifact_key FROM jobs WHERE needs_cleanup=? AND id>? ORDER BY id LIMIT 32",
                (2 if remote else 1, after),
            )
        ]

    @_serialized
    def local_space(self) -> tuple[int, list[str]]:
        # One snapshot: a cancelled local ZIP moves from retained to reclaimable.
        rows = self._db.execute("""
            SELECT NULL, COALESCE(SUM(stored_bytes),0) FROM jobs WHERE needs_cleanup=0
            UNION ALL SELECT id, 0 FROM jobs WHERE needs_cleanup=1
        """)
        retained = int(next(rows)[1])
        return retained, [row[0] for row in rows]

    @_serialized
    def queue_remote_delete(self, key: str) -> None:
        self._db.execute("UPDATE jobs SET needs_cleanup=2,stored_bytes=0 WHERE id=?", (key,))

    @_serialized
    def finish_cleanup(self, key: str) -> None:
        self._db.execute("DELETE FROM jobs WHERE id=? AND status='expired'", (key,))
        self._db.execute("UPDATE jobs SET needs_cleanup=0,stored_bytes=0,artifact_key=NULL WHERE id=?", (key,))

    @_serialized
    def pending(self, count: int) -> list[tuple[str, bytes]]:
        return [
            (r[0], r[1])
            for r in self._db.execute(
                "SELECT id,targets FROM jobs WHERE status='queued' AND needs_cleanup=0 ORDER BY created_at LIMIT ?",
                (count,),
            )
        ]

    @_serialized
    def start_job(self, key: str) -> bool:
        return bool(
            self._db.execute(
                "UPDATE jobs SET status='running',updated_at=? WHERE id=? AND status='queued' AND needs_cleanup=0",
                (time.time(), key),
            ).rowcount
        )

    @_serialized
    def fail(self, key: str, message: str) -> None:
        self._db.execute(
            """UPDATE jobs SET status='failed',error=?,updated_at=?,needs_cleanup=1,targets=NULL
            WHERE id=? AND status IN ('running','queued')""",
            (message, time.time(), key),
        )

    @_serialized
    def progress(self, key: str, total: int, completed: int | None = None) -> None:
        self._db.execute(
            "UPDATE jobs SET downloaded_bytes=?,completed_files=COALESCE(?,completed_files),updated_at=? WHERE id=?",
            (total, completed, time.time(), key),
        )

    @_serialized
    def set_artifact(self, key: str, artifact: str) -> None:
        self._db.execute("UPDATE jobs SET artifact_key=? WHERE id=?", (artifact, key))

    @_serialized
    def succeed(self, key: str, size: int) -> None:
        self._db.execute(
            """UPDATE jobs SET status='succeeded',stored_bytes=?,targets=NULL,updated_at=?
            WHERE id=? AND status='running'""",
            (size, time.time(), key),
        )

    @_serialized
    def artifacts(self) -> list[str]:
        return [r[0] for r in self._db.execute("SELECT artifact_key FROM jobs WHERE artifact_key IS NOT NULL")]

    @_serialized
    def _close(self) -> None:
        for name in ("_db", "_election"):
            if conn := self.__dict__.get(name):
                conn.close()

    async def close(self) -> None:
        try:
            await self._close()
        finally:
            self._executor.shutdown()
