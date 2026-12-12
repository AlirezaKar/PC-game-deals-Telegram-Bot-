"""Async HTTP client for the documented IsThereAnyDeal v2 API.

Documentation and usage terms: https://docs.isthereanydeal.com/
The API key is sent only in the ITAD-API-Key header and is never logged.
"""

import asyncio
import json as jsonlib
import random
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.providers.base import ProviderHTTPError, ProviderRateLimitError, ProviderSchemaError

JSON = dict[str, Any] | list[Any]
Sleep = Callable[[float], Awaitable[None]]
Random = Callable[[float, float], float]


class ITADClient:
    """A pooled, bounded-response IsThereAnyDeal API client."""

    provider_name = "itad"
    default_base_url = "https://api.isthereanydeal.com"
    max_response_bytes = 5 * 1024 * 1024

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = default_base_url,
        timeout: httpx.Timeout | None = None,
        max_connections: int = 20,
        max_keepalive_connections: int = 10,
        max_attempts: int = 3,
        base_retry_delay: float = 0.5,
        max_retry_delay: float = 8.0,
        http_client: httpx.AsyncClient | None = None,
        sleep: Sleep = asyncio.sleep,
        random_between: Random = random.uniform,
    ) -> None:
        if not api_key.strip():
            raise ValueError("An IsThereAnyDeal API key is required")
        if max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        parsed_base = urlsplit(base_url)
        if (
            parsed_base.scheme != "https"
            or not parsed_base.hostname
            or parsed_base.username
            or parsed_base.password
        ):
            raise ValueError("ITAD base URL must be a credential-free HTTPS URL")
        self._base_url = base_url.rstrip("/")
        self._headers = {
            "ITAD-API-Key": api_key,
            "Accept": "application/json",
            "User-Agent": "pc-game-deals-telegram-bot/0.1.0 (private use)",
        }
        self._sleep = sleep
        self._random_between = random_between
        self._max_attempts = max_attempts
        self._base_retry_delay = base_retry_delay
        self._max_retry_delay = max_retry_delay
        self._owns_client = http_client is None
        self._http = http_client or httpx.AsyncClient(
            timeout=timeout or httpx.Timeout(connect=10, read=30, write=10, pool=10),
            limits=httpx.Limits(
                max_connections=max_connections,
                max_keepalive_connections=max_keepalive_connections,
            ),
            headers={"Accept": "application/json"},
        )

    async def __aenter__(self) -> "ITADClient":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def close(self) -> None:
        """Close only the client this instance constructed."""

        if self._owns_client:
            await self._http.aclose()

    async def get_json(self, path: str, *, params: Mapping[str, Any] | None = None) -> JSON:
        return await self._request_json("GET", path, params=params)

    async def post_json(
        self,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json: Any,
    ) -> JSON:
        return await self._request_json("POST", path, params=params, json=json)

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
    ) -> JSON:
        url = f"{self._base_url}/{path.lstrip('/')}"
        for attempt in range(self._max_attempts):
            try:
                async with self._http.stream(
                    method,
                    url,
                    params=params,
                    json=json,
                    headers=self._headers,
                ) as response:
                    if response.status_code == 429:
                        raise ProviderRateLimitError(
                            self._parse_retry_after(response.headers.get("Retry-After"))
                        )
                    if response.status_code >= 500:
                        if attempt + 1 < self._max_attempts:
                            retry = True
                        else:
                            raise ProviderHTTPError(response.status_code)
                    elif response.status_code >= 400:
                        raise ProviderHTTPError(response.status_code)
                    else:
                        retry = False
                        content_length = response.headers.get("Content-Length")
                        try:
                            declared_size = int(content_length) if content_length else None
                        except ValueError:
                            declared_size = None
                        if declared_size is not None and declared_size > self.max_response_bytes:
                            raise ProviderSchemaError(
                                "Provider response exceeded the configured size limit"
                            )
                        chunks: list[bytes] = []
                        total_bytes = 0
                        async for chunk in response.aiter_bytes():
                            total_bytes += len(chunk)
                            if total_bytes > self.max_response_bytes:
                                raise ProviderSchemaError(
                                    "Provider response exceeded the configured size limit"
                                )
                            chunks.append(chunk)
                        try:
                            payload = jsonlib.loads(b"".join(chunks))
                        except (UnicodeDecodeError, jsonlib.JSONDecodeError) as error:
                            raise ProviderSchemaError("Provider returned malformed JSON") from error
                        if not isinstance(payload, dict | list):
                            raise ProviderSchemaError("Provider returned an unexpected JSON value")
                        return payload
            except (httpx.TimeoutException, httpx.NetworkError) as error:
                if attempt + 1 >= self._max_attempts:
                    raise ProviderHTTPError(503) from error
                retry = True

            if retry:
                await self._wait_before_retry(attempt)
        raise ProviderHTTPError(503)

    async def _wait_before_retry(self, attempt: int) -> None:
        delay = min(self._base_retry_delay * (2**attempt), self._max_retry_delay)
        await self._sleep(delay * self._random_between(0.8, 1.2))

    @staticmethod
    def _parse_retry_after(value: str | None) -> float | None:
        if not value:
            return None
        try:
            return max(0.0, float(value))
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(value)
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=UTC)
                return max(0.0, (retry_at - datetime.now(UTC)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                return None
