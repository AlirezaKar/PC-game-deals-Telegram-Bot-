"""Local browsing of verified free-to-keep and Free Weekend promotions."""

from datetime import UTC, datetime

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.handlers.common import ensure_message_user
from app.bot.presentation import escape, format_local_time, safe_link, source_attribution
from app.database.models import Store
from app.database.repositories.offers import PromotionRepository
from app.database.repositories.users import UserStorePreferenceRepository
from app.domain.entities import PromotionCandidate
from app.domain.enums import PromotionType, VerificationStatus
from app.services.eligibility import EligibilityPolicy

router = Router(name="promotions")
ELIGIBILITY = EligibilityPolicy()


def _user_enabled_type(preferences, promotion_type: PromotionType) -> bool:
    return {
        PromotionType.FREE_TO_KEEP: preferences.notify_free_to_keep,
        PromotionType.FREE_WEEKEND: preferences.notify_free_weekends,
        PromotionType.PERMANENT_FREE: preferences.notify_permanent_free,
        PromotionType.FREE_TRIAL: False,
        PromotionType.OTHER: False,
    }[promotion_type]


async def _render_promotions(
    session: AsyncSession,
    user,
    preferences,
    promotion_type: PromotionType,
) -> str:
    records = await PromotionRepository(session).list_active(
        promotion_type,
        allowed_verification=(
            VerificationStatus.VERIFIED,
            VerificationStatus.PROVIDER_ASSERTED,
            VerificationStatus.UNVERIFIED,
        ),
        limit=100,
    )
    preferences_by_store = {
        item.store_id: item.enabled
        for item in await UserStorePreferenceRepository(session).list_for_user(user.id)
    }
    now = datetime.now(UTC)
    confirmed: list[str] = []
    unverified: list[str] = []
    region_unverified: list[str] = []
    for promotion in records:
        store = (
            await session.get(Store, promotion.store_id) if promotion.store_id is not None else None
        )
        if store and not preferences_by_store.get(store.id, True):
            continue
        candidate = PromotionCandidate(
            title=promotion.title,
            promotion_type=promotion.promotion_type,
            verification_status=promotion.verification_status,
            claim_url=promotion.claim_url,
            starts_at=promotion.starts_at,
            ends_at=promotion.ends_at,
            provider=promotion.provider,
            provider_promotion_id=promotion.provider_promotion_id,
            provider_store_id=str(promotion.store_id) if promotion.store_id else None,
            store_name=store.name if store else None,
            description=promotion.description,
            product_type="game",
            entitlement_type=promotion.entitlement_type,
            region=promotion.region,
            is_region_verified=promotion.is_region_verified,
            is_active=promotion.is_active,
            is_upcoming=bool(promotion.starts_at and promotion.starts_at > now),
        )
        if not _user_enabled_type(preferences, promotion.promotion_type):
            continue
        link = safe_link(promotion.claim_url)
        title = escape(promotion.title)
        linked_title = f'<a href="{escape(link)}">{title}</a>' if link else title
        store_line = f"\n🏪 {escape(store.name)}" if store else ""
        deadline_text = (
            format_local_time(promotion.ends_at, preferences.preferred_timezone)
            if promotion.ends_at
            else None
        )
        deadline = (
            f"\n⏳ Ends: {escape(deadline_text)}" if deadline_text else "\n⏳ Deadline not reported"
        )
        attribution = source_attribution(promotion.provider)
        entry = f"🎁 {linked_title}{store_line}{deadline}\nSource: {attribution}"
        if promotion.verification_status == VerificationStatus.UNVERIFIED:
            if promotion.is_active and not candidate.is_upcoming:
                unverified.append(entry)
            continue
        decision = ELIGIBILITY.promotion_for_user(
            candidate,
            user=user,
            preferences=preferences,
            store_enabled=preferences_by_store.get(promotion.store_id, True)
            if promotion.store_id
            else True,
            now=now,
        )
        if decision.eligible:
            confirmed.append(entry)
        elif decision.reason == "region_unverified":
            region_unverified.append(entry)

    if not confirmed and not unverified and not region_unverified:
        return "No active promotions found for this category and your current settings."
    heading = (
        "<b>Active Free-to-Keep promotions</b>"
        if promotion_type == PromotionType.FREE_TO_KEEP
        else "<b>Active Free Weekends</b>\nAccess is temporary, not permanent ownership."
    )
    pieces = [heading]
    if confirmed:
        pieces.append("\n\n".join(confirmed[:10]))
    if unverified:
        pieces.append(
            "<b>Unverified candidates — not confirmed offers</b>\n" + "\n\n".join(unverified[:5])
        )
    if region_unverified:
        pieces.append(
            "<b>Region not verified — availability may differ</b>\n"
            + "\n\n".join(region_unverified[:5])
        )
    return "\n\n".join(pieces)


@router.message(Command("freegames"))
async def freegames_command(message: Message, session: AsyncSession) -> None:
    user, preferences = await ensure_message_user(session, message)
    text = await _render_promotions(session, user, preferences, PromotionType.FREE_TO_KEEP)
    await message.answer(text, disable_web_page_preview=True)


@router.message(Command("weekends"))
async def weekends_command(message: Message, session: AsyncSession) -> None:
    user, preferences = await ensure_message_user(session, message)
    text = await _render_promotions(session, user, preferences, PromotionType.FREE_WEEKEND)
    await message.answer(text, disable_web_page_preview=True)
