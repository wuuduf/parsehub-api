"""Outbound-request SSRF guard.

The gateway and the packaging job both fetch attacker-influenced URLs. A plain
"resolve, check the IP is public, then let httpx connect by hostname" leaves a
DNS-rebinding window: httpx re-resolves the hostname at connect time, so the IP
that was validated is not necessarily the IP that gets connected to.

``guarded_client`` closes that window at the socket layer. Its httpcore network
backend resolves the host, rejects the request unless *every* resolved address
is globally routable, and connects to the validated IP literal — while TLS is
still negotiated against the original hostname (SNI + certificate verification
happen in a separate ``start_tls`` step), so certificates validate correctly.

When an outbound proxy is configured the connection goes to the trusted proxy
(which performs its own resolution), so pinning is neither possible nor needed;
``guarded_client`` returns a plain client in that case. ``allow_private`` (dev
only) disables the guard entirely.

``open_stream`` additionally pre-validates each redirect hop so callers get a
friendly ``MEDIA_URL_REJECTED`` instead of an opaque connection error for the
common case, and follows redirects manually so every hop is re-checked.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from urllib.parse import urljoin, urlsplit

import httpcore
import httpx

from .tls import shared_ssl_context


class OutboundError(Exception):
    def __init__(self, status_code: int, code: str, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.retryable = retryable


MAX_REDIRECTS = 6
_REDIRECT_STATUSES = {301, 302, 303, 307, 308}

DNS_TIMEOUT = 5.0
# getaddrinfo blocks its thread for as long as the resolver takes and cannot be interrupted.
# On the event loop's small default pool a few slow lookups would also stall every other
# asyncio.to_thread() caller, including API key checks, so lookups get their own threads.
_dns_executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="dns")


class BlockedAddressError(Exception):
    """Raised inside the network backend when a host resolves to a non-public address."""


async def _resolve_public_addresses(hostname: str, port: int | None, scheme: str) -> list[str]:
    lookup = partial(socket.getaddrinfo, hostname, port or (443 if scheme == "https" else 80), type=socket.SOCK_STREAM)
    try:
        async with asyncio.timeout(DNS_TIMEOUT):
            infos = await asyncio.get_running_loop().run_in_executor(_dns_executor, lookup)
    except (socket.gaierror, TimeoutError) as exc:
        raise OutboundError(502, "MEDIA_DNS_FAILED", "媒体域名解析失败", retryable=True) from exc
    addresses: list[str] = []
    for info in infos:
        address = str(info[4][0])
        if not ipaddress.ip_address(address).is_global:
            raise OutboundError(400, "MEDIA_URL_REJECTED", "媒体地址不符合安全策略")
        addresses.append(address)
    if not addresses:
        raise OutboundError(502, "MEDIA_DNS_FAILED", "媒体域名解析失败", retryable=True)
    return addresses


class _PinningBackend(httpcore.AnyIOBackend):
    """Resolves + validates the host, then connects using only the approved IP literals.

    TLS (SNI + cert verification) is applied afterwards by httpcore against the
    original hostname, so pinning the socket to an IP does not weaken TLS.
    """

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[object] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        loop = asyncio.get_running_loop()
        deadline = None if timeout is None else loop.time() + timeout
        try:
            async with asyncio.timeout_at(deadline):
                addresses = await _resolve_public_addresses(host, port, "https" if port == 443 else "http")
                candidates = list(dict.fromkeys(addresses))
                for index, address in enumerate(candidates):
                    remaining = len(candidates) - index
                    attempt = None if deadline is None else max(0, deadline - loop.time()) / remaining
                    try:
                        return await super().connect_tcp(
                            address,
                            port,
                            timeout=attempt,
                            local_address=local_address,
                            socket_options=socket_options,  # type: ignore[arg-type]
                        )
                    except (httpcore.ConnectError, httpcore.ConnectTimeout):
                        if remaining == 1:
                            raise
        except TimeoutError as exc:
            raise httpcore.ConnectTimeout() from exc
        except OutboundError as exc:
            if exc.retryable:  # the lookup failed; the address was not rejected by policy
                raise httpcore.ConnectError(str(exc)) from exc
            raise BlockedAddressError(host) from exc
        raise httpcore.ConnectError("No resolved addresses")


async def validate_public_url(url: str, *, allow_private: bool = False) -> None:
    """Reject non-http(s) schemes, embedded credentials, and private/loopback hosts."""
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise OutboundError(400, "MEDIA_URL_REJECTED", "媒体地址不符合安全策略")
    if allow_private:
        return
    await _resolve_public_addresses(parsed.hostname, parsed.port, parsed.scheme)


def guarded_client(*, timeout: int, proxy: str | None = None, allow_private: bool = False) -> httpx.AsyncClient:
    """Build an httpx client whose direct connections are pinned to validated public IPs.

    With a proxy set (trusted egress) or allow_private (dev), returns a plain client.
    """
    if proxy or allow_private:
        return httpx.AsyncClient(timeout=timeout, follow_redirects=False, proxy=proxy, verify=shared_ssl_context())
    transport = httpx.AsyncHTTPTransport(retries=0, verify=shared_ssl_context())
    transport._pool._network_backend = _PinningBackend()
    return httpx.AsyncClient(transport=transport, timeout=timeout, follow_redirects=False)


async def open_stream(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    allow_private: bool = False,
) -> httpx.Response:
    """Open a streaming response, validating and IP-pinning every redirect hop.

    The returned response is still open — the caller owns closing it. Enforcement
    happens in the client's pinning backend; the per-hop pre-check here only
    produces a friendlier error for the common (non-rebinding) case.
    """
    current_url = url
    for _ in range(MAX_REDIRECTS):
        await validate_public_url(current_url, allow_private=allow_private)
        request = client.build_request(method, current_url, headers=headers)
        try:
            response = await client.send(request, stream=True)
        except (httpx.ConnectError, BlockedAddressError) as exc:
            if _is_blocked_address(exc):
                raise OutboundError(400, "MEDIA_URL_REJECTED", "媒体地址不符合安全策略") from exc
            raise
        if response.status_code not in _REDIRECT_STATUSES:
            return response
        location = response.headers.get("location")
        await response.aclose()
        if not location:
            raise OutboundError(502, "MEDIA_UPSTREAM_FAILED", "媒体重定向缺少目标地址")
        next_url = urljoin(current_url, location)
        old, new = httpx.URL(current_url), httpx.URL(next_url)
        if (old.scheme, old.host, old.port) != (new.scheme, new.host, new.port):
            headers = {
                key: value
                for key, value in headers.items()
                if key.lower() in {"accept", "accept-encoding", "user-agent", "range", "if-range"}
            }
            client.cookies.clear()
        current_url = next_url
    raise OutboundError(502, "MEDIA_REDIRECT_LIMIT", "媒体重定向次数过多")


def _is_blocked_address(exc: BaseException) -> bool:
    seen: BaseException | None = exc
    while seen is not None:
        if isinstance(seen, BlockedAddressError):
            return True
        seen = seen.__cause__ or seen.__context__
    return False
