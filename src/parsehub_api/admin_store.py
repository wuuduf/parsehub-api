from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken

from .cookie_policies import get_cookie_policy


@dataclass(frozen=True, slots=True)
class APIKeyPrincipal:
    identity: str
    name: str
    daily_quota: int | None


class CredentialUnreadableError(Exception):
    """A stored credential can no longer be decrypted (e.g. ``PARSEHUB_TOKEN_SECRET`` changed)."""

    def __init__(self, platform: str) -> None:
        super().__init__(f"stored proxy for {platform} cannot be decrypted")
        self.platform = platform


@dataclass(frozen=True, slots=True)
class PlatformCredential:
    platform: str
    cookie: str | None
    proxy: str | None
    updated_at: int | None = None


class AdminStore:
    """SQLite-backed store for API keys (HMAC-digested) and per-platform credentials
    (Fernet-encrypted). Synchronous and thread-safe (RLock); async callers must wrap
    calls in ``asyncio.to_thread`` to avoid blocking the event loop."""

    def __init__(self, path: str, secret: str, last_used_resolution: int = 60) -> None:
        self.path = path
        self._last_used_resolution = last_used_resolution
        self._hmac_secret = secret.encode()
        fernet_key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest())
        self._fernet = Fernet(fernet_key)
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(path, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA busy_timeout=5000")
        self._db_lock = threading.RLock()
        self._initialize()

    def close(self) -> None:
        with self._db_lock:
            self._connection.close()

    def create_api_key(self, name: str, daily_quota: int | None = None) -> tuple[dict, str]:
        raw_key = f"ph_{secrets.token_urlsafe(32)}"
        key_id = f"key_{uuid.uuid4().hex}"
        now = int(time.time())
        with self._db_lock:
            self._connection.execute(
                """INSERT INTO api_keys(id, name, key_digest, prefix, enabled, daily_quota, created_at)
                VALUES (?, ?, ?, ?, 1, ?, ?)""",
                (key_id, name.strip(), self._digest(raw_key), raw_key[:10], daily_quota, now),
            )
            self._connection.commit()
        return self.get_api_key(key_id), raw_key

    def list_api_keys(self) -> list[dict]:
        with self._db_lock:
            rows = self._connection.execute(
                """SELECT id, name, prefix, enabled, daily_quota, created_at, last_used_at
                FROM api_keys ORDER BY created_at DESC"""
            ).fetchall()
        return [dict(row) for row in rows]

    def get_api_key(self, key_id: str) -> dict:
        with self._db_lock:
            row = self._connection.execute(
                "SELECT id, name, prefix, enabled, daily_quota, created_at, last_used_at FROM api_keys WHERE id = ?",
                (key_id,),
            ).fetchone()
        if row is None:
            raise KeyError(key_id)
        return dict(row)

    def update_api_key(
        self,
        key_id: str,
        *,
        name: str | None = None,
        enabled: bool | None = None,
        daily_quota: int | None = None,
        set_quota: bool = False,
    ) -> dict:
        with self._db_lock:
            current = self.get_api_key(key_id)
            self._connection.execute(
                "UPDATE api_keys SET name = ?, enabled = ?, daily_quota = ? WHERE id = ?",
                (
                    name.strip() if name is not None else current["name"],
                    int(enabled) if enabled is not None else current["enabled"],
                    daily_quota if set_quota else current["daily_quota"],
                    key_id,
                ),
            )
            self._connection.commit()
        return self.get_api_key(key_id)

    def delete_api_key(self, key_id: str) -> bool:
        with self._db_lock:
            cursor = self._connection.execute("DELETE FROM api_keys WHERE id = ?", (key_id,))
            self._connection.commit()
        return cursor.rowcount > 0

    def authenticate_api_key(self, raw_key: str) -> APIKeyPrincipal | None:
        now = int(time.time())
        with self._db_lock:
            row = self._connection.execute(
                "SELECT id, name, daily_quota, last_used_at FROM api_keys WHERE key_digest = ? AND enabled = 1",
                (self._digest(raw_key),),
            ).fetchone()
            if row is None:
                return None
            # Throttle the write: one UPDATE+commit per request would put a synchronous
            # fsync on the hot auth path. A minute of granularity on "last used" is plenty.
            last_used = row["last_used_at"] or 0
            if now - last_used >= self._last_used_resolution:
                self._connection.execute("UPDATE api_keys SET last_used_at = ? WHERE id = ?", (now, row["id"]))
                self._connection.commit()
        return APIKeyPrincipal(identity=row["id"], name=row["name"], daily_quota=row["daily_quota"])

    def list_credentials(self, platforms: list[dict]) -> list[dict]:
        with self._db_lock:
            rows = {
                row["platform"]: row
                for row in self._connection.execute(
                    "SELECT platform, cookie_ciphertext, proxy, updated_at FROM platform_credentials"
                ).fetchall()
            }
        return [
            {
                "platform": item["id"],
                "name": item["name"],
                "cookie_configured": bool(rows.get(item["id"]) and rows[item["id"]]["cookie_ciphertext"]),
                "proxy": self._proxy_display(rows[item["id"]]["proxy"]) if rows.get(item["id"]) else None,
                "updated_at": rows[item["id"]]["updated_at"] if rows.get(item["id"]) else None,
                "cookie_policy": get_cookie_policy(item["id"]).public(),
            }
            for item in platforms
        ]

    def set_credential(
        self, platform: str, cookie: str | None, proxy: str | None, *, preserve_proxy: bool = False
    ) -> None:
        with self._db_lock, self._connection:
            self._connection.execute("BEGIN IMMEDIATE")
            current = self._connection.execute(
                "SELECT cookie_ciphertext, proxy FROM platform_credentials WHERE platform = ?", (platform,)
            ).fetchone()
            encrypted = (
                self._fernet.encrypt(cookie.encode()).decode()
                if cookie
                else (current["cookie_ciphertext"] if current is not None else None)
            )
            self._connection.execute(
                """INSERT INTO platform_credentials(platform, cookie_ciphertext, proxy, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(platform) DO UPDATE SET cookie_ciphertext=excluded.cookie_ciphertext,
                proxy=excluded.proxy, updated_at=excluded.updated_at""",
                (
                    platform,
                    encrypted,
                    current["proxy"] if preserve_proxy and current else self._encrypt_proxy(proxy),
                    int(time.time()),
                ),
            )
            self._connection.commit()

    def _encrypt_proxy(self, value: str | None) -> str | None:
        return "fernet:" + self._fernet.encrypt(value.strip().encode()).decode() if value else None

    def _decrypt_proxy(self, value: str | None) -> str | None:
        return self._fernet.decrypt(value.removeprefix("fernet:").encode()).decode() if value else None

    def _proxy_display(self, value: str | None) -> str | None:
        if not value:
            return None
        try:
            parsed = urlsplit(self._decrypt_proxy(value) or "")
            host = parsed.hostname
            if parsed.scheme not in {"http", "https", "socks5", "socks5h"} or not host:
                return "已配置"
            if ":" in host:
                host = f"[{host}]"
            return f"{parsed.scheme}://{host}" + (f":{parsed.port}" if parsed.port else "")
        except InvalidToken:
            return "无法解密，请重新保存"
        except ValueError:
            return "已配置"

    def clear_credential(self, platform: str) -> None:
        with self._db_lock:
            self._connection.execute("DELETE FROM platform_credentials WHERE platform = ?", (platform,))
            self._connection.commit()

    def get_credential(self, platform: str) -> PlatformCredential:
        with self._db_lock:
            row = self._connection.execute(
                "SELECT cookie_ciphertext, proxy, updated_at FROM platform_credentials WHERE platform = ?",
                (platform,),
            ).fetchone()
        if row is None:
            return PlatformCredential(platform, None, None)
        cookie = None
        if row["cookie_ciphertext"]:
            try:
                cookie = self._fernet.decrypt(row["cookie_ciphertext"].encode()).decode()
            except InvalidToken:
                cookie = None
        try:
            proxy = self._decrypt_proxy(row["proxy"])
        except InvalidToken as exc:
            # Unlike a lost cookie, silently dropping a configured proxy would send
            # requests out directly, so refuse instead and let the operator re-save it.
            raise CredentialUnreadableError(platform) from exc
        return PlatformCredential(platform, cookie, proxy, row["updated_at"])

    def get_showcase_config(self, platforms: list[str], default_limit: int = 12) -> dict[str, dict]:
        """Merge stored showcase config over defaults (all platforms enabled by default)."""
        with self._db_lock:
            rows = {
                row["platform"]: row
                for row in self._connection.execute(
                    "SELECT platform, enabled, position, item_limit FROM showcase_config"
                ).fetchall()
            }
        config: dict[str, dict] = {}
        for index, platform in enumerate(platforms):
            row = rows.get(platform)
            config[platform] = {
                "enabled": bool(row["enabled"]) if row else True,
                "position": row["position"] if row else index,
                "item_limit": row["item_limit"] if row and row["item_limit"] else default_limit,
            }
        return config

    def set_showcase_config(
        self,
        platform: str,
        *,
        enabled: bool | None = None,
        position: int | None = None,
        item_limit: int | None = None,
    ) -> None:
        with self._db_lock:
            current = self._connection.execute(
                "SELECT enabled, position, item_limit FROM showcase_config WHERE platform = ?", (platform,)
            ).fetchone()
            base_enabled = current["enabled"] if current else 1
            base_position = current["position"] if current else 0
            base_limit = current["item_limit"] if current else None
            self._connection.execute(
                """INSERT INTO showcase_config(platform, enabled, position, item_limit)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(platform) DO UPDATE SET enabled=excluded.enabled,
                position=excluded.position, item_limit=excluded.item_limit""",
                (
                    platform,
                    int(enabled) if enabled is not None else base_enabled,
                    position if position is not None else base_position,
                    item_limit if item_limit is not None else base_limit,
                ),
            )
            self._connection.commit()

    def get_setting(self, key: str, default: str = "") -> str:
        with self._db_lock:
            row = self._connection.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self._db_lock:
            self._connection.execute(
                """INSERT INTO app_settings(key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
                (key, value),
            )
            self._connection.commit()

    def _digest(self, value: str) -> str:
        return hmac.new(self._hmac_secret, value.encode(), hashlib.sha256).hexdigest()

    def _initialize(self) -> None:
        with self._db_lock:
            self._connection.executescript(
                """
            PRAGMA journal_mode=WAL;
            PRAGMA foreign_keys=ON;
            CREATE TABLE IF NOT EXISTS api_keys (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                key_digest TEXT NOT NULL UNIQUE,
                prefix TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                daily_quota INTEGER,
                created_at INTEGER NOT NULL,
                last_used_at INTEGER
            );
            CREATE TABLE IF NOT EXISTS platform_credentials (
                platform TEXT PRIMARY KEY,
                cookie_ciphertext TEXT,
                proxy TEXT,
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS showcase_config (
                platform TEXT PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 1,
                position INTEGER NOT NULL DEFAULT 0,
                item_limit INTEGER
            );
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
            )
            with self._connection:
                self._connection.execute("BEGIN IMMEDIATE")
                legacy = self._connection.execute(
                    "SELECT platform, proxy FROM platform_credentials "
                    "WHERE proxy IS NOT NULL AND proxy NOT LIKE 'fernet:%'"
                ).fetchall()
                self._connection.executemany(
                    "UPDATE platform_credentials SET proxy=? WHERE platform=?",
                    [(self._encrypt_proxy(row["proxy"]), row["platform"]) for row in legacy],
                )
