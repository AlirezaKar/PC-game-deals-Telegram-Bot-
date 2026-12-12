"""Validate and persist provider promotion candidates idempotently."""

from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit

from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import Settings, get_settings
from app.database.models import Game, Promotion, Store
from app.database.repositories.catalogue import GameRepository, StoreRepository
from app.database.repositories.offers import PromotionRepository
from app.domain.entities import PromotionCandidate
from app.domain.provider_models import NormalizedStore
from app.services.identity_resolution import GameIdentityResolver, StoreIdentityResolver
from app.services.normalization import NormalizationService


class InvalidPromotionError(ValueError):
    """The promotion is missing evidence required for safe persistence."""


@dataclass(frozen=True, slots=True)
class PromotionIngestResult:
    promotion: Promotion
    store: Store | None
    game: Game | None
    created: bool


class PromotionIngestionService:
    """Upsert promotion candidates while preserving verification and region evidence."""

    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.repository = PromotionRepository(session)
        self.games = GameRepository(session)
        self.stores = StoreRepository(session)
        self.store_resolver = StoreIdentityResolver(self.stores)
        self.game_resolver = GameIdentityResolver(self.games)

    async def ingest(self, candidate: PromotionCandidate) -> PromotionIngestResult:
        self._validate(candidate)
        provider = (candidate.provider or "").strip().casefold()
        external_id = (candidate.provider_promotion_id or "").strip()
        now = datetime.now(UTC)

        store: Store | None = None
        if candidate.provider_store_id and candidate.store_name:
            country = candidate.region.strip().upper() if candidate.region else self.settings.region
            store = (
                await self.store_resolver.resolve(
                    NormalizedStore(
                        provider=provider,
                        provider_store_id=candidate.provider_store_id.strip(),
                        name=candidate.store_name.strip(),
                        country=country,
                        is_active=True,
                    )
                )
            ).store

        game: Game | None = None
        if candidate.provider_game_id:
            game = (
                await self.game_resolver.resolve(
                    title=candidate.title,
                    provider=provider,
                    external_id=candidate.provider_game_id,
                    external_url=candidate.source_url,
                )
            ).game
        else:
            normalized_title = NormalizationService.normalize_title(candidate.title)
            matches = await self.games.find_by_normalized_title(normalized_title)
            game = matches[0] if len(matches) == 1 else None

        promotion = await self.repository.get_by_provider_id(provider, external_id)
        created = promotion is None
        values = {
            "game_id": game.id if game else None,
            "store_id": store.id if store else None,
            "promotion_type": candidate.promotion_type,
            "title": candidate.title.strip(),
            "description": candidate.description,
            "claim_url": candidate.claim_url.strip(),
            "starts_at": self._as_utc(candidate.starts_at),
            "ends_at": self._as_utc(candidate.ends_at),
            "region": candidate.region.strip().upper() if candidate.region else None,
            "is_region_verified": bool(candidate.region and candidate.is_region_verified),
            "entitlement_type": candidate.entitlement_type,
            "verification_status": candidate.verification_status,
            "is_active": candidate.is_active and not candidate.is_upcoming,
            "last_seen_at": now,
        }
        if promotion is None:
            promotion = Promotion(
                provider=provider,
                provider_promotion_id=external_id,
                first_seen_at=now,
                **values,
            )
            await self.repository.add(promotion)
        else:
            for key, value in values.items():
                setattr(promotion, key, value)
            await self.session.flush()
        return PromotionIngestResult(promotion, store, game, created)

    @staticmethod
    def _validate(candidate: PromotionCandidate) -> None:
        if not candidate.title.strip() or len(candidate.title) > 500:
            raise InvalidPromotionError("Promotion title is missing or too long")
        if (
            not candidate.provider
            or not candidate.provider.strip()
            or not candidate.provider_promotion_id
            or not candidate.provider_promotion_id.strip()
            or len(candidate.provider.strip()) > 80
            or len(candidate.provider_promotion_id.strip()) > 255
        ):
            raise InvalidPromotionError("Provider and stable promotion ID are required")
        if candidate.product_type and candidate.product_type.casefold() != "game":
            raise InvalidPromotionError("Only game promotions are supported")
        if candidate.starts_at is not None and candidate.starts_at.tzinfo is None:
            raise InvalidPromotionError("Promotion start must be timezone-aware")
        if candidate.ends_at is not None and candidate.ends_at.tzinfo is None:
            raise InvalidPromotionError("Promotion end must be timezone-aware")
        try:
            parsed = urlsplit(candidate.claim_url.strip())
        except ValueError as error:
            raise InvalidPromotionError("Promotion claim URL is malformed") from error
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise InvalidPromotionError("Promotion claim URL must be credential-free HTTPS")
        if candidate.region and len(candidate.region.strip()) != 2:
            raise InvalidPromotionError("Promotion region must be a two-letter code")

    @staticmethod
    def _as_utc(value: datetime | None) -> datetime | None:
        return value.astimezone(UTC) if value is not None else None
