"""Shared provider errors, health, and capability contracts."""

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum


class ProviderError(Exception):
    """Base class for provider failures safe to handle at the service boundary."""

    def __init__(self, message: str, *, code: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class ProviderCapabilityError(ProviderError):
    """Adapter operation is not supported or not verified for this source."""

    def __init__(self, capability: str) -> None:
        super().__init__(
            f"Provider capability is unavailable: {capability}",
            code="capability_unavailable",
        )
        self.capability = capability


class ProviderRateLimitError(ProviderError):
    """Provider rejected a request with HTTP 429."""

    def __init__(self, retry_after_seconds: float | None) -> None:
        super().__init__("Provider rate limit reached", code="rate_limited", retryable=True)
        self.retry_after_seconds = retry_after_seconds


class ProviderHTTPError(ProviderError):
    """Non-success provider response with no body or credential leakage."""

    def __init__(self, status_code: int) -> None:
        super().__init__(
            f"Provider returned HTTP {status_code}",
            code=f"http_{status_code}",
            retryable=status_code >= 500,
        )
        self.status_code = status_code


class ProviderSchemaError(ProviderError):
    """Provider response does not conform to the expected response contract."""

    def __init__(self, message: str = "Provider response schema is invalid") -> None:
        super().__init__(message, code="schema_error")


class ProviderHealthStatus(StrEnum):
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    RATE_LIMITED = "RATE_LIMITED"
    SCHEMA_ERROR = "SCHEMA_ERROR"
    AUTH_ERROR = "AUTH_ERROR"
    DISABLED = "DISABLED"


@dataclass(frozen=True, slots=True)
class ProviderCapabilities:
    regular_deals: bool = False
    regional_prices: bool = False
    price_history: bool = False
    free_to_keep: bool = False
    free_weekends: bool = False
    store_catalogue: bool = False
    interactive_search: bool = False
    background_polling_permitted: bool = False


@dataclass(frozen=True, slots=True)
class ProviderHealth:
    provider: str
    status: ProviderHealthStatus
    checked_at: datetime
    message: str | None = None

    @classmethod
    def healthy(cls, provider: str) -> "ProviderHealth":
        return cls(provider, ProviderHealthStatus.HEALTHY, datetime.now(UTC))
