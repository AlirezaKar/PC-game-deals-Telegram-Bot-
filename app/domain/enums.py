"""Stable domain enum values shared by services and persistence."""

from enum import StrEnum


class PromotionType(StrEnum):
    FREE_TO_KEEP = "FREE_TO_KEEP"
    FREE_WEEKEND = "FREE_WEEKEND"
    PERMANENT_FREE = "PERMANENT_FREE"
    FREE_TRIAL = "FREE_TRIAL"
    OTHER = "OTHER"


class VerificationStatus(StrEnum):
    VERIFIED = "VERIFIED"
    PROVIDER_ASSERTED = "PROVIDER_ASSERTED"
    UNVERIFIED = "UNVERIFIED"
    REJECTED = "REJECTED"


class NotificationStatus(StrEnum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    SENT = "SENT"
    RETRY = "RETRY"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class ProviderSyncStatus(StrEnum):
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
