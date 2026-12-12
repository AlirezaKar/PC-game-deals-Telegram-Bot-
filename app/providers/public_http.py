"""Small async JSON HTTP client for unauthenticated public provider APIs."""

import asyncio
import json
import random
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.providers.base import ProviderHTTPError, ProviderRateLimitError, ProviderSchemaError

PublicJSON = dict[str, Any] | list[Any]
Sleep = Callable[[float], Awaitable[None]]


class PublicJSONClient:
    """Pooled GET-only client with bounded bodies and polite transient retries."""

    def __init__(
        self,
        base_url: str,
        *,
        user_agent: str = "pc-game-deals-telegram-bot/0.1.0 (private use)",
        timeout: httpx.Timeout | None = None,
        max_connections: int = 10,
        max_response_bytes: int = 5 * 1024 * 1024,
        max_attempts: int = 3,
        http_client: httpx.AsyncClient | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        parsed = urlsplit(base_url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("provider base URL must be a credential-free HTTPS URL")
        if max_attempts < 1 or max_response_bytes < 1:
            raise ValueError("HTTP retry and response limits must be positive")
        self._base_url = base_url.rstrip("/")
        self._max_attempts = max_attempts
        self._max_response_bytes = max_response_bytes
        self._sleep = sleep
        self._owns_client = http_client is None
        self._http = http_client or httpx.AsyncClient(
            timeout=timeout or httpx.Timeout(connect=10, read=25, write=10, pool=10),
            limits=httpx.Limits(max_connections=max_connections),
            headers={"Accept": "application/json", "User-Agent": user_agent},
        )
        self._headers = {"Accept": "application/json", "User-Agent": user_agent}

    async def close(self) -> None:
        if self._owns_client:
            await self._http.aclose()

    async def get_json(
        self, path: str = "", *, params: Mapping[str, Any] | None = None
    ) -> PublicJSON:
        url = f"{self._base_url}/{path.lstrip('/')}"
        for attempt in range(self._max_attempts):
            try:
                async with self._http.stream(
                    "GET", url, params=params, headers=self._headers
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
                        declared = response.headers.get("Content-Length")
                        try:
                            declared_size = int(declared) if declared else None
                        except ValueError:
                            declared_size = None
                        if declared_size is not None and declared_size > self._max_response_bytes:
                            raise ProviderSchemaError("Provider response exceeded the size limit")
                        body: list[bytes] = []
                        size = 0
                        async for chunk in response.aiter_bytes():
                            size += len(chunk)
                            if size > self._max_response_bytes:
                                raise ProviderSchemaError(
                                    "Provider response exceeded the size limit"
                                )
                            body.append(chunk)
                        try:
                            payload = json.loads(b"".join(body))
                        except (UnicodeDecodeError, json.JSONDecodeError) as error:
                            raise ProviderSchemaError("Provider returned malformed JSON") from error
                        if not isinstance(payload, dict | list):
                            raise ProviderSchemaError("Provider returned an unexpected JSON value")
                        return payload
            except (httpx.TimeoutException, httpx.NetworkError) as error:
                if attempt + 1 >= self._max_attempts:
                    raise ProviderHTTPError(503) from error
                retry = True
            if retry:
                await self._sleep(min(0.5 * (2**attempt), 8.0) * random.uniform(0.8, 1.2))
        raise ProviderHTTPError(503)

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
