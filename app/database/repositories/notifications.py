"""PostgreSQL transactional-outbox repository methods."""

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import NotificationEvent
from app.domain.enums import NotificationStatus


class NotificationEventRepository:
    """Insert idempotent outbox events using the recipient fingerprint key."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def insert_if_new(self, event: NotificationEvent) -> bool:
        values = {
            "recipient_id": event.recipient_id,
            "event_type": event.event_type,
            "deal_id": event.deal_id,
            "promotion_id": event.promotion_id,
            "event_fingerprint": event.event_fingerprint,
            "payload_json": event.payload_json or {},
            "status": event.status or NotificationStatus.PENDING,
            "attempt_count": event.attempt_count or 0,
            "next_attempt_at": event.next_attempt_at,
            "sent_at": event.sent_at,
            "telegram_message_id": event.telegram_message_id,
            "last_error_code": event.last_error_code,
            "last_error_at": event.last_error_at,
            "processing_started_at": event.processing_started_at,
        }
        if event.id is not None:
            values["id"] = event.id
        statement = (
            pg_insert(NotificationEvent)
            .values(**values)
            .on_conflict_do_nothing(constraint="uq_notification_recipient_fingerprint")
            .returning(NotificationEvent.id)
        )
        inserted_id = await self.session.scalar(statement)
        return inserted_id is not None
