"""Translate core outbound policy failures to the public HTTP error contract."""

import httpx

from parsehub.utils import netguard

from .errors import APIError

guarded_client = netguard.guarded_client


async def validate_public_url(url: str, *, allow_private: bool = False) -> None:
    try:
        await netguard.validate_public_url(url, allow_private=allow_private)
    except netguard.OutboundError as exc:
        raise APIError(exc.status_code, exc.code, str(exc), retryable=exc.retryable) from exc


async def open_stream(
    client: httpx.AsyncClient, method: str, url: str, *, headers: dict[str, str], allow_private: bool = False
) -> httpx.Response:
    try:
        response: httpx.Response = await netguard.open_stream(
            client, method, url, headers=headers, allow_private=allow_private
        )
        return response
    except netguard.OutboundError as exc:
        raise APIError(exc.status_code, exc.code, str(exc), retryable=exc.retryable) from exc
