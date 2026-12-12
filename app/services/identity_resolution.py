"""External game/store identity resolution with no unsafe fuzzy auto-merges."""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from difflib import SequenceMatcher
from hashlib import sha256
from uuid import UUID

from app.database.models import ExternalGameID, ExternalStoreID, Game, Store
from app.database.repositories.catalogue import GameRepository, StoreRepository
from app.domain.provider_models import NormalizedDeal, NormalizedStore
from app.services.normalization import NormalizationService


class UnsupportedProductTypeError(ValueError):
    """The identity layer only creates canonical records for full games."""


@dataclass(frozen=True, slots=True)
class IdentityCandidate:
    game_id: UUID
    title: str
    confidence: float


@dataclass(frozen=True, slots=True)
class GameIdentityResolution:
    game: Game
    match_method: str
    possible_duplicates: tuple[IdentityCandidate, ...] = ()


@dataclass(frozen=True, slots=True)
class StoreIdentityResolution:
    store: Store
    match_method: str


class GameIdentityResolver:
    """Resolve exact IDs first; exact normalized titles next; fuzzy only suggests."""

    def __init__(self, repository: GameRepository, *, fuzzy_threshold: float = 0.88) -> None:
        if not 0.5 <= fuzzy_threshold <= 1:
            raise ValueError("fuzzy threshold must be between 0.5 and 1")
        self.repository = repository
        self.fuzzy_threshold = fuzzy_threshold

    async def resolve_deal(self, deal: NormalizedDeal) -> GameIdentityResolution:
        if deal.product_type.strip().casefold() != "game":
            raise UnsupportedProductTypeError("Only full-game products can be resolved")
        return await self.resolve(
            title=deal.game_title,
            provider=deal.provider,
            external_id=deal.provider_game_id,
        )

    async def resolve(
        self,
        *,
        title: str,
        provider: str,
        external_id: str,
        external_url: str | None = None,
    ) -> GameIdentityResolution:
        if not provider.strip() or not external_id.strip():
            raise ValueError("provider and external game ID are required")
        canonical_title = unicodedata_normalize_title(title)
        normalized_title = NormalizationService.normalize_title(canonical_title)

        mapping = await self.repository.get_external_mapping(provider, external_id)
        if mapping is not None:
            game = await self.repository.get(mapping.game_id)
            if game is None:
                raise RuntimeError("external game mapping points to a missing canonical game")
            return GameIdentityResolution(game, "exact_external_id")

        exact_matches = await self.repository.find_by_normalized_title(normalized_title)
        if len(exact_matches) == 1:
            game = exact_matches[0]
            await self._attach_mapping(
                game.id,
                provider,
                external_id,
                external_url,
                confidence=Decimal("0.900"),
                match_method="normalized_exact_title",
            )
            return GameIdentityResolution(game, "normalized_exact_title")

        fuzzy_candidates = await self._find_fuzzy_candidates(normalized_title)
        # Ambiguous exact titles and fuzzy matches both create a separate record;
        # they are shown as candidates for later manual linking, never merged.
        game = Game(title=canonical_title, normalized_title=normalized_title)
        await self.repository.add(game)
        await self._attach_mapping(
            game.id,
            provider,
            external_id,
            external_url,
            confidence=Decimal("1.000"),
            match_method="provider_identity",
        )
        return GameIdentityResolution(
            game,
            "new_provider_identity",
            fuzzy_candidates,
        )

    async def _find_fuzzy_candidates(self, normalized_title: str) -> tuple[IdentityCandidate, ...]:
        games = await self.repository.list_for_identity_candidates()
        candidates: list[IdentityCandidate] = []
        for game in games:
            similarity = SequenceMatcher(None, normalized_title, game.normalized_title).ratio()
            if similarity >= self.fuzzy_threshold:
                candidates.append(IdentityCandidate(game.id, game.title, similarity))
        candidates.sort(key=lambda item: (-item.confidence, item.title.casefold()))
        return tuple(candidates[:10])

    async def _attach_mapping(
        self,
        game_id: UUID,
        provider: str,
        external_id: str,
        external_url: str | None,
        *,
        confidence: Decimal,
        match_method: str,
    ) -> None:
        await self.repository.add_external_mapping(
            ExternalGameID(
                game_id=game_id,
                provider=provider,
                external_id=external_id,
                external_url=external_url,
                confidence=confidence,
                match_method=match_method,
                verified_at=None,
            )
        )


class StoreIdentityResolver:
    """Resolve store IDs; unmatched providers get provider-specific canonical keys."""

    def __init__(self, repository: StoreRepository) -> None:
        self.repository = repository

    async def resolve(self, source: NormalizedStore) -> StoreIdentityResolution:
        country = source.country.strip().upper()
        if len(country) != 2 or not source.provider_store_id.strip():
            raise ValueError("a two-letter country and external store ID are required")
        mapping = await self.repository.find_external_mapping(
            source.provider, source.provider_store_id, country
        )
        now = datetime.now(UTC)
        if mapping is not None:
            mapping.is_active = source.is_active
            mapping.last_synced_at = now
            store = await self.repository.session.get(Store, mapping.store_id)
            if store is None:
                raise RuntimeError("external store mapping points to a missing canonical store")
            return StoreIdentityResolution(store, "exact_external_store_id")

        name_matches = await self.repository.find_by_name_exact(source.name)
        if len(name_matches) == 1:
            store = name_matches[0]
            method = "exact_store_name"
        else:
            external_hash = sha256(source.provider_store_id.encode("utf-8")).hexdigest()[:20]
            canonical_key = (
                f"source:{source.provider.casefold()}:{country.casefold()}:{external_hash}"
            )
            store = await self.repository.add(
                Store(
                    canonical_key=canonical_key[:120],
                    name=source.name.strip(),
                    is_active=source.is_active,
                )
            )
            method = "provider_store_identity"
        await self.repository.add_external_mapping(
            ExternalStoreID(
                store_id=store.id,
                provider=source.provider,
                external_store_id=source.provider_store_id,
                country=country,
                is_active=source.is_active,
                last_synced_at=now,
            )
        )
        return StoreIdentityResolution(store, method)


def unicodedata_normalize_title(title: str) -> str:
    """Store a trimmed display title without altering meaningful edition text."""

    canonical = " ".join(title.split()).strip()
    if not canonical:
        raise ValueError("game title cannot be empty")
    return canonical
