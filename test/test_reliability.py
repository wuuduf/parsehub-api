"""Unit tests for the reliability/security primitives that had no coverage:
auth-failure lockout, cache/quota bounds, circuit breaker, SSRF validation and
IP pinning, and media-token signing.
"""

import asyncio
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpcore
from fastapi.testclient import TestClient

from parsehub_api.cache import TTLCache
from parsehub_api.circuit import CircuitBreaker
from parsehub_api.errors import APIError
from parsehub_api.main import create_app
from parsehub_api.media import MediaTarget, MediaTokenStore
from parsehub_api.metrics import DailyQuota
from parsehub_api.netguard import validate_public_url
from parsehub_api.rate_limit import AuthFailureGuard, InMemoryRateLimiter
from parsehub_api.settings import Settings
from parsehub_api.signing import issue_token, verify_token


def run(coro):
    return asyncio.run(coro)


class AuthFailureGuardTest(unittest.TestCase):
    def test_locks_out_after_threshold_and_resets_on_success(self):
        guard = AuthFailureGuard(max_failures=3, window=300)

        async def scenario():
            for _ in range(3):
                self.assertEqual((await guard.blocked("1.2.3.4"))[0], False)
                await guard.record_failure("1.2.3.4")
            blocked, retry_after = await guard.blocked("1.2.3.4")
            self.assertTrue(blocked)
            self.assertGreater(retry_after, 0)
            # A different origin is unaffected.
            self.assertFalse((await guard.blocked("9.9.9.9"))[0])
            # Successful auth clears the counter.
            await guard.reset("1.2.3.4")
            self.assertFalse((await guard.blocked("1.2.3.4"))[0])

        run(scenario())

    def test_origin_eviction_is_bounded(self):
        guard = AuthFailureGuard(max_failures=5, window=1, max_origins=10)

        async def scenario():
            for i in range(50):
                await guard.record_failure(f"origin-{i}")
            self.assertLessEqual(len(guard._failures), 10)

        run(scenario())


class TTLCacheTest(unittest.TestCase):
    def test_evicts_when_over_max_items(self):
        cache = TTLCache(ttl=300, max_items=3)

        async def scenario():
            for i in range(5):
                await cache.set(f"k{i}", i)
            self.assertLessEqual(len(cache._items), 3)

        run(scenario())

    def test_expired_entries_are_dropped(self):
        cache = TTLCache(ttl=0, max_items=10)

        async def scenario():
            await cache.set("k", "v")
            # ttl=0 → entry is already expired on read.
            self.assertIsNone(await cache.get("k"))

        run(scenario())


class MediaTokenStoreTest(unittest.TestCase):
    def test_roundtrip_and_max_items(self):
        store = MediaTokenStore("secret", ttl=300, max_items=2)

        async def scenario():
            token, _ = await store.issue(MediaTarget(url="https://x/1", filename="1", headers={}))
            resolved = await store.resolve(token)
            self.assertEqual(resolved.url, "https://x/1")
            for i in range(5):
                await store.issue(MediaTarget(url=f"https://x/{i}", filename=str(i), headers={}))
            self.assertLessEqual(len(store._targets), 2)

        run(scenario())

    def test_tampered_token_rejected(self):
        store = MediaTokenStore("secret", ttl=300)

        async def scenario():
            token, _ = await store.issue(MediaTarget(url="https://x/1", filename="1", headers={}))
            token_id, expires, _sig = token.split(".", 2)
            forged = f"{token_id}.{expires}.AAAAAAAA"
            with self.assertRaises(APIError) as ctx:
                await store.resolve(forged)
            self.assertEqual(ctx.exception.status_code, 410)

        run(scenario())


class SigningTest(unittest.TestCase):
    def test_issue_verify_roundtrip(self):
        secret = b"k"
        token, token_id, _expires = issue_token(secret, 300)
        self.assertEqual(verify_token(secret, token), token_id)

    def test_wrong_secret_rejected(self):
        token, _, _ = issue_token(b"k", 300)
        with self.assertRaises(APIError):
            verify_token(b"other", token)

    def test_expired_token_rejected(self):
        token, _, _ = issue_token(b"k", -1)
        with self.assertRaises(APIError):
            verify_token(b"k", token)

    def test_malformed_token_rejected(self):
        with self.assertRaises(APIError) as ctx:
            verify_token(b"k", "not-a-token")
        self.assertEqual(ctx.exception.status_code, 404)


class CircuitBreakerTest(unittest.TestCase):
    def test_opens_after_threshold_then_half_opens(self):
        breaker = CircuitBreaker(threshold=2, cooldown=0)

        async def scenario():
            self.assertTrue(await breaker.allow("p"))
            await breaker.failure("p")
            await breaker.failure("p")
            # cooldown=0 → immediately allowed again (half-open probe).
            self.assertTrue(await breaker.allow("p"))
            await breaker.success("p")
            snapshot = await breaker.snapshot()
            self.assertEqual(snapshot["p"], "closed")

        run(scenario())

    def test_stays_open_within_cooldown(self):
        breaker = CircuitBreaker(threshold=1, cooldown=3600)

        async def scenario():
            await breaker.failure("p")
            self.assertFalse(await breaker.allow("p"))

        run(scenario())


class DailyQuotaTest(unittest.TestCase):
    def test_blocks_over_limit_and_bounds_memory(self):
        quota = DailyQuota(limit=2, max_identities=10)

        async def scenario():
            self.assertEqual((await quota.consume("a"))[0], True)
            self.assertEqual((await quota.consume("a"))[0], True)
            self.assertEqual((await quota.consume("a"))[0], False)
            for i in range(50):
                await quota.consume(f"id-{i}")
            self.assertLessEqual(len(quota._usage), 10)

        run(scenario())

    def test_per_key_limit_override(self):
        quota = DailyQuota(limit=1000)

        async def scenario():
            allowed, remaining = await quota.consume("a", limit=1)
            self.assertTrue(allowed)
            self.assertEqual(remaining, 0)
            self.assertEqual((await quota.consume("a", limit=1))[0], False)

        run(scenario())


class RateLimiterTest(unittest.TestCase):
    def test_allows_then_blocks(self):
        limiter = InMemoryRateLimiter(requests=2, window=60)

        async def scenario():
            self.assertEqual((await limiter.allow("k"))[0], True)
            self.assertEqual((await limiter.allow("k"))[0], True)
            blocked, retry = await limiter.allow("k")
            self.assertFalse(blocked)
            self.assertGreater(retry, 0)

        run(scenario())


class SSRFValidationTest(unittest.TestCase):
    def test_rejects_non_http_scheme(self):
        with self.assertRaises(APIError):
            run(validate_public_url("file:///etc/passwd"))

    def test_rejects_embedded_credentials(self):
        with self.assertRaises(APIError):
            run(validate_public_url("https://user:pass@example.com/x"))

    def test_rejects_loopback_and_private(self):
        for url in ("http://127.0.0.1/x", "http://169.254.169.254/latest", "http://10.0.0.1/x"):
            with self.assertRaises(APIError) as ctx:
                run(validate_public_url(url))
            self.assertEqual(ctx.exception.code, "MEDIA_URL_REJECTED")

    def test_allow_private_skips_checks(self):
        # Should not raise even though the host is loopback.
        run(validate_public_url("http://127.0.0.1/x", allow_private=True))


# ---------------------------------------------------------------------------
# Integration: lockout + media rate limit via the real app
# ---------------------------------------------------------------------------


class _FakeParser:
    def get_platforms(self):
        return [{"id": "xhs", "name": "小红书", "supported_types": ["图文"]}]

    def get_platform(self, text):
        return None

    async def parse(self, text, **kwargs):  # pragma: no cover - not exercised here
        raise AssertionError("parse should not be called in these tests")


def _client(**overrides):
    values = {
        "api_keys": ("good-key",),
        "admin_token": "admin-token",
        "admin_db_path": str(Path(tempfile.mkdtemp()) / "admin.db"),
        "rate_limit_requests": 100,
    }
    values.update(overrides)
    app = create_app(settings=Settings(**values), parser=_FakeParser())
    return TestClient(app, raise_server_exceptions=False)


class AuthLockoutIntegrationTest(unittest.TestCase):
    def test_repeated_bad_keys_get_locked_then_good_key_is_also_blocked(self):
        client = _client()
        last = None
        for _ in range(25):
            last = client.get("/api/v1/platforms", headers={"Authorization": "Bearer wrong"})
        self.assertEqual(last.status_code, 429)
        self.assertEqual(last.json()["error"]["code"], "AUTH_LOCKED")
        # While locked, even a valid key is refused (origin-level lockout).
        good = client.get("/api/v1/platforms", headers={"Authorization": "Bearer good-key"})
        self.assertEqual(good.status_code, 429)

    def test_success_resets_failure_counter(self):
        client = _client()
        # A few failures below the threshold...
        for _ in range(5):
            client.get("/api/v1/platforms", headers={"Authorization": "Bearer wrong"})
        # ...then a success should clear them so we never lock out.
        ok = client.get("/api/v1/platforms", headers={"Authorization": "Bearer good-key"})
        self.assertEqual(ok.status_code, 200)
        for _ in range(15):
            client.get("/api/v1/platforms", headers={"Authorization": "Bearer wrong"})
        # 5 + 15 = 20 total failures but the reset in the middle means we are still under the cap.
        still_ok = client.get("/api/v1/platforms", headers={"Authorization": "Bearer good-key"})
        self.assertEqual(still_ok.status_code, 200)


class MediaRateLimitIntegrationTest(unittest.TestCase):
    def test_media_endpoint_is_rate_limited(self):
        client = _client(media_rate_limit_requests=3, media_rate_limit_window=60)
        # Unsigned token → each request still passes through the limiter first.
        codes = [client.get("/api/v1/media/bad-token").status_code for _ in range(6)]
        self.assertIn(429, codes)


class SSRFPinningIntegrationTest(unittest.TestCase):
    def test_connection_retries_validated_addresses_within_one_deadline(self):
        from parsehub.utils import netguard

        async def scenario():
            stream = object()
            connect = AsyncMock(side_effect=[httpcore.ConnectError(), stream])
            candidates = ["2606:4700:4700::1111", "1.1.1.1"]
            with (
                patch.object(netguard, "_resolve_public_addresses", new=AsyncMock(return_value=candidates)) as resolve,
                patch.object(httpcore.AnyIOBackend, "connect_tcp", new=connect),
            ):
                result = await netguard._PinningBackend().connect_tcp("cdn.example", 443, timeout=1)
            self.assertIs(result, stream)
            resolve.assert_awaited_once_with("cdn.example", 443, "https")
            self.assertEqual([call.args[0] for call in connect.await_args_list], candidates)
            self.assertLessEqual(connect.await_args_list[0].kwargs["timeout"], 0.5)
            self.assertLessEqual(connect.await_args_list[1].kwargs["timeout"], 1)

            async def stall(*args, **kwargs):
                await asyncio.Future()

            with (
                patch.object(netguard, "_resolve_public_addresses", new=AsyncMock(return_value=candidates)),
                patch.object(httpcore.AnyIOBackend, "connect_tcp", side_effect=stall),
                self.assertRaises(httpcore.ConnectTimeout),
            ):
                await asyncio.wait_for(netguard._PinningBackend().connect_tcp("cdn.example", 443, timeout=0.04), 1)

        run(scenario())

    def test_gateway_rejects_private_target_when_not_allowed(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _EchoHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            from parsehub_api.media import MediaGateway

            gateway = MediaGateway(timeout=5, max_bytes=1024, allow_private=False)
            target = MediaTarget(url=f"http://127.0.0.1:{server.server_port}/x", filename="x", headers={})

            async def scenario():
                # Build a minimal fake request object with the attributes proxy() reads.
                class _Req:
                    method = "GET"
                    headers: dict = {}

                with self.assertRaises(APIError) as ctx:
                    await gateway.proxy(_Req(), target)
                self.assertEqual(ctx.exception.code, "MEDIA_URL_REJECTED")

            run(scenario())
        finally:
            server.shutdown()


class _EchoHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    unittest.main()
