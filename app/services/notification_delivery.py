"""Reliable best-effort delivery of the PostgreSQL notification outbox."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.presentation import (
    escape,
    format_local_time,
    format_money,
    safe_link,
    source_attribution,
)
from app.config.settings import Settings
from app.database.models import NotificationEvent, User, UserPreference
from app.domain.enums import NotificationStatus

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ClaimedNotification:
    event_id: UUID
    recipient_id: UUID
    chat_id: int
    event_type: str
    payload: dict[str, Any]
    timezone_name: str
    attempt_count: int


class NotificationDeliveryWorker:
    """Claim events transactionally, send outside locks, then record the outcome.

    Delivery is at-least-once: Telegram may accept a message immediately before a
    process crash prevents the SENT state from committing. Idempotency prevents
    duplicate queue entries, but Telegram does not expose a send idempotency key.
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        bot: Bot,
        settings: Settings,
    ) -> None:
        self.session_factory = session_factory
        self.bot = bot
        self.settings = settings

    async def run_once(self) -> int:
        claimed = await self._claim_due()
        sent = 0
        for item in claimed:
            if _event_expired(item):
                await self._finish(item.event_id, NotificationStatus.CANCELLED, "offer_expired")
                continue
            if item.attempt_count > self.settings.notification_max_attempts:
                await self._finish(item.event_id, NotificationStatus.FAILED, "attempts_exhausted")
                continue
            try:
                message = _render_notification(item)
                result = await self.bot.send_message(
                    chat_id=item.chat_id,
                    text=message,
                    disable_web_page_preview=True,
                )
            except TelegramRetryAfter as error:
                await self._retry(item, "telegram_rate_limited", float(error.retry_after))
            except (TelegramNetworkError, TelegramServerError) as error:
                await self._handle_transient(item, error)
            except TelegramForbiddenError:
                await self._finish(
                    item.event_id, NotificationStatus.FAILED, "recipient_unavailable"
                )
                await self._deactivate_user(item.recipient_id)
            except (TelegramBadRequest, TelegramAPIError) as error:
                await self._finish(
                    item.event_id,
                    NotificationStatus.FAILED,
                    f"telegram_{type(error).__name__.casefold()}",
                )
            else:
                await self._finish(
                    item.event_id,
                    NotificationStatus.SENT,
                    None,
                    sent_at=datetime.now(UTC),
                    telegram_message_id=result.message_id,
                )
                sent += 1
            await asyncio.sleep(0.05)
        return sent

    async def _claim_due(self) -> list[ClaimedNotification]:
        now = datetime.now(UTC)
        stale_before = now - timedelta(minutes=15)
        ready = and_(
            NotificationEvent.status.in_((NotificationStatus.PENDING, NotificationStatus.RETRY)),
            or_(
                NotificationEvent.next_attempt_at.is_(None),
                NotificationEvent.next_attempt_at <= now,
            ),
            NotificationEvent.attempt_count <= self.settings.notification_max_attempts,
        )
        stale = and_(
            NotificationEvent.status == NotificationStatus.PROCESSING,
            NotificationEvent.processing_started_at < stale_before,
            NotificationEvent.attempt_count <= self.settings.notification_max_attempts,
        )
        async with self.session_factory() as session, session.begin():
            result = await session.execute(
                select(NotificationEvent, User, UserPreference)
                .join(User, User.id == NotificationEvent.recipient_id)
                .join(UserPreference, UserPreference.user_id == User.id)
                .where(
                    User.is_active.is_(True),
                    UserPreference.notifications_paused.is_(False),
                    or_(ready, stale),
                )
                .order_by(NotificationEvent.created_at)
                .limit(self.settings.notification_batch_size)
                .with_for_update(skip_locked=True, of=NotificationEvent)
            )
            items: list[ClaimedNotification] = []
            for event, user, preferences in result.tuples():
                event.status = NotificationStatus.PROCESSING
                event.processing_started_at = now
                event.attempt_count += 1
                items.append(
                    ClaimedNotification(
                        event_id=event.id,
                        recipient_id=user.id,
                        chat_id=user.telegram_chat_id,
                        event_type=event.event_type,
                        payload=dict(event.payload_json or {}),
                        timezone_name=preferences.preferred_timezone,
                        attempt_count=event.attempt_count,
                    )
                )
            return items

    async def _handle_transient(self, item: ClaimedNotification, error: Exception) -> None:
        retry_seconds = min(3600, 15 * (2 ** max(item.attempt_count - 1, 0)))
        if item.attempt_count >= self.settings.notification_max_attempts:
            await self._finish(item.event_id, NotificationStatus.FAILED, "retry_limit_reached")
        else:
            await self._retry(item, f"telegram_{type(error).__name__.casefold()}", retry_seconds)

    async def _retry(self, item: ClaimedNotification, code: str, delay: float) -> None:
        if item.attempt_count >= self.settings.notification_max_attempts:
            await self._finish(item.event_id, NotificationStatus.FAILED, "retry_limit_reached")
            return
        await self._finish(
            item.event_id,
            NotificationStatus.RETRY,
            code,
            next_attempt_at=datetime.now(UTC) + timedelta(seconds=max(1.0, delay)),
        )

    async def _finish(
        self,
        event_id: UUID,
        status: NotificationStatus,
        error_code: str | None,
        *,
        sent_at: datetime | None = None,
        telegram_message_id: int | None = None,
        next_attempt_at: datetime | None = None,
    ) -> None:
        now = datetime.now(UTC)
        async with self.session_factory() as session, session.begin():
            event = await session.get(NotificationEvent, event_id)
            if event is None:
                return
            event.status = status
            event.processing_started_at = None
            event.last_error_code = error_code
            event.last_error_at = now if error_code else None
            event.next_attempt_at = next_attempt_at
            if sent_at is not None:
                event.sent_at = sent_at
                event.telegram_message_id = telegram_message_id

    async def _deactivate_user(self, user_id: UUID) -> None:
        async with self.session_factory() as session, session.begin():
            user = await session.get(User, user_id)
            if user is not None:
                user.is_active = False
            await session.execute(
                update(NotificationEvent)
                .where(
                    NotificationEvent.recipient_id == user_id,
                    NotificationEvent.status.in_(
                        (NotificationStatus.PENDING, NotificationStatus.RETRY)
                    ),
                )
                .values(status=NotificationStatus.CANCELLED)
            )


def _event_expired(item: ClaimedNotification, now: datetime | None = None) -> bool:
    key = "expires_at" if item.event_type == "DEAL" else "ends_at"
    value = item.payload.get(key)
    if value is None or value == "unknown":
        return False
    if not isinstance(value, str):
        return True
    try:
        ends_at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return True
    if ends_at.tzinfo is None:
        return True
    current = now or datetime.now(UTC)
    return ends_at.astimezone(UTC) <= current.astimezone(UTC)


def _render_notification(item: ClaimedNotification) -> str:
    payload = item.payload
    kind = item.event_type
    if kind == "DEAL":
        title = str(payload.get("game_title") or "PC game deal")
        url = safe_link(str(payload.get("deal_url") or ""))
        linked_title = f'<a href="{escape(url)}">{escape(title)}</a>' if url else escape(title)
        current = _money(payload.get("current_price"), payload.get("currency"))
        original = _money(payload.get("original_price"), payload.get("currency"))
        provider = source_attribution(str(payload.get("provider") or ""))
        expiry = _format_iso_time(payload.get("expires_at"), item.timezone_name)
        discount = escape(str(payload.get("discount_percent") or 0))
        store_name = escape(str(payload.get("store_name") or "Store"))
        region = escape(str(payload.get("region") or ""))
        lines = [
            f"🎮 <b>{linked_title}</b>",
            f"🔥 <b>{discount}% OFF</b> · <s>{original}</s> → <b>{current}</b>",
        ]
        if payload.get("historical_low"):
            lines.append(f"📉 <b>{escape(str(payload['historical_low']))}</b>")
        lines.extend([f"🏪 {store_name} · {region}", f"Source: {provider}"])
        if expiry:
            lines.append(f"⏳ Expires: {escape(expiry)}")
        return "\n".join(lines)

    title = str(payload.get("title") or "Free game promotion")
    url = safe_link(str(payload.get("claim_url") or ""))
    linked_title = f'<a href="{escape(url)}">{escape(title)}</a>' if url else escape(title)
    label = {
        "FREE_TO_KEEP": "Free to keep",
        "FREE_WEEKEND": "Free Weekend — temporary access, not ownership",
        "PERMANENT_FREE": "Permanently free",
    }.get(kind, "Game promotion")
    provider = source_attribution(str(payload.get("provider") or ""))
    lines = [f"🎁 <b>{escape(label)}</b>", linked_title]
    if payload.get("store_name"):
        lines.append(f"🏪 {escape(str(payload['store_name']))}")
    if payload.get("description"):
        description = str(payload["description"]).strip()[:800]
        if description:
            lines.append(escape(description))
    expiry = _format_iso_time(payload.get("ends_at"), item.timezone_name)
    if expiry:
        lines.append(f"⏳ Ends: {escape(expiry)}")
    lines.append(f"Source: {provider}")
    return "\n".join(lines)


def _money(amount: Any, currency: Any) -> str:
    try:
        value = Decimal(str(amount))
        if not value.is_finite():
            raise InvalidOperation
        return format_money(value, str(currency or "USD"))
    except (InvalidOperation, ValueError, TypeError):
        return "price unavailable"


def _format_iso_time(value: Any, timezone_name: str) -> str | None:
    if not isinstance(value, str) or value == "unknown":
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return format_local_time(parsed, timezone_name)
