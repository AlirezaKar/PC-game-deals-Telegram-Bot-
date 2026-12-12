"""Unit tests for Phase 4 normalization, identity, offer, and alert policy."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.database.models import (
    Deal,
    ExternalGameID,
    Game,
    NotificationEvent,
    PriceObservation,
    Promotion,
    Store,
    User,
    UserPreference,
)
from app.domain.entities import PromotionCandidate
from app.domain.enums import NotificationStatus, PromotionType, VerificationStatus
from app.domain.policies import DiscountBand, discount_band, evaluate_deal_discount
from app.domain.provider_models import NormalizedDeal, NormalizedStore
from app.services.deal_upsert import DealUpserter, InvalidRegularDealError
from app.services.eligibility import EligibilityPolicy
from app.services.historical_low import assess_store_historical_low
from app.services.identity_resolution import GameIdentityResolver, StoreIdentityResolver
from app.services.normalization import NormalizationService
from app.services.notification_events import (
    NotificationEventPlanner,
    NotificationRecipient,
    deal_event_fingerprint,
    promotion_event_fingerprint,
)

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


def normalized_deal(**overrides) -> NormalizedDeal:
    values = {
        "provider": "itad",
        "provider_game_id": "itad-game-1",
        "game_title": "Example Game",
        "product_type": "game",
        "provider_store_id": "61",
        "store_name": "Steam",
        "provider_deal_id": "deal-1",
        "deal_url": "https://store.example/deal-1",
        "original_price": Decimal("19.99"),
        "current_price": Decimal("4.99"),
        "currency": "USD",
        "discount_percent": 75,
        "region": "US",
        "is_region_verified": True,
        "source_timestamp": None,
        "expires_at": NOW + timedelta(days=3),
        "is_active": True,
    }
    values.update(overrides)
    return NormalizedDeal(**values)


class FakeGameRepository:
    def __init__(self, games=None, mappings=None) -> None:
        self.games = list(games or [])
        self.mappings = dict(mappings or {})
        self.added_mappings: list[ExternalGameID] = []

    async def get_external_mapping(self, provider: str, external_id: str):
        return self.mappings.get((provider, external_id))

    async def get(self, game_id):
        return next((game for game in self.games if game.id == game_id), None)

    async def find_by_normalized_title(self, normalized_title: str):
        return [game for game in self.games if game.normalized_title == normalized_title]

    async def list_for_identity_candidates(self):
        return list(self.games)

    async def add(self, game: Game):
        game.id = game.id or uuid4()
        self.games.append(game)
        return game

    async def add_external_mapping(self, mapping: ExternalGameID):
        self.added_mappings.append(mapping)
        self.mappings[(mapping.provider, mapping.external_id)] = mapping
        return mapping


class FakeStoreRepository:
    def __init__(self) -> None:
        self.mappings = {}
        self.match_by_name: list[Store] = []
        self.added_mappings = []
        self.stores = []
        self.session = SimpleNamespace(get=self.get_store)

    async def get_store(self, model, store_id):
        return next((store for store in self.stores if store.id == store_id), None)

    async def find_external_mapping(self, provider, external_store_id, country):
        return self.mappings.get((provider, external_store_id, country))

    async def find_by_name_exact(self, name):
        return self.match_by_name

    async def add(self, store):
        store.id = store.id or uuid4()
        self.stores.append(store)
        return store

    async def add_external_mapping(self, mapping):
        self.added_mappings.append(mapping)
        self.mappings[(mapping.provider, mapping.external_store_id, mapping.country)] = mapping
        return mapping


class FakeSession:
    async def flush(self):
        return None


class FakeDealRepository:
    def __init__(self, deal=None) -> None:
        self.deal = deal

    async def get_canonical_offer(self, *_):
        return self.deal

    async def add(self, deal):
        deal.id = deal.id or uuid4()
        self.deal = deal
        return deal


class FakeObservationRepository:
    def __init__(self) -> None:
        self.latest = None
        self.added = []

    async def latest_for_source(self, **_):
        return self.latest

    async def add(self, observation):
        self.added.append(observation)
        self.latest = observation
        return observation


class FakeOutboxRepository:
    def __init__(self) -> None:
        self.events = {}

    async def insert_if_new(self, event):
        key = (event.recipient_id, event.event_fingerprint)
        if key in self.events:
            return False
        self.events[key] = event
        return True


def test_title_normalization_preserves_edition_and_subtitle() -> None:
    normalize = NormalizationService.normalize_title
    assert normalize("  Ｃafé—Quest: Definitive Edition  ") == "café quest definitive edition"
    assert normalize("Example Game: Definitive Edition") != normalize("Example Game")


def test_discount_bands_and_policy_reject_100_percent_as_promotion() -> None:
    assert discount_band(89) == DiscountBand.MAJOR
    assert discount_band(90) == DiscountBand.EXTREME
    assert discount_band(100) == DiscountBand.REQUIRES_PROMOTION_CLASSIFICATION
    deal = normalized_deal(discount_percent=100, current_price=Decimal("0"))
    decision = evaluate_deal_discount(
        deal, minimum_discount_percent=75, region="US", currency="USD"
    )
    assert not decision.qualifies
    assert decision.reason == "requires_promotion_classification"


@pytest.mark.asyncio
async def test_game_resolver_uses_exact_external_id_first() -> None:
    game = Game(id=uuid4(), title="Different display", normalized_title="different display")
    mapping = ExternalGameID(game_id=game.id, provider="itad", external_id="known")
    repository = FakeGameRepository([game], {("itad", "known"): mapping})
    result = await GameIdentityResolver(repository).resolve(
        title="Provider spelling", provider="itad", external_id="known"
    )
    assert result.game.id == game.id
    assert result.match_method == "exact_external_id"


@pytest.mark.asyncio
async def test_exact_normalized_title_links_mapping_without_new_game() -> None:
    game = Game(id=uuid4(), title="Dragon Quest IV", normalized_title="dragon quest iv")
    repository = FakeGameRepository([game])
    result = await GameIdentityResolver(repository).resolve(
        title="Dragon Quest IV!", provider="itad", external_id="external-1"
    )
    assert result.game.id == game.id
    assert result.match_method == "normalized_exact_title"
    assert len(repository.added_mappings) == 1
    assert repository.added_mappings[0].confidence == Decimal("0.900")


@pytest.mark.asyncio
async def test_fuzzy_match_is_a_candidate_never_an_automatic_merge() -> None:
    possible = Game(id=uuid4(), title="Sky Racer 2", normalized_title="sky racer 2")
    repository = FakeGameRepository([possible])
    result = await GameIdentityResolver(repository, fuzzy_threshold=0.7).resolve(
        title="Sky Racer II", provider="itad", external_id="new-id"
    )
    assert result.game.id != possible.id
    assert result.possible_duplicates[0].game_id == possible.id
    assert result.match_method == "new_provider_identity"


@pytest.mark.asyncio
async def test_similar_edition_titles_do_not_auto_merge() -> None:
    original = Game(id=uuid4(), title="Example Game", normalized_title="example game")
    repository = FakeGameRepository([original])
    result = await GameIdentityResolver(repository, fuzzy_threshold=0.5).resolve(
        title="Example Game Definitive Edition", provider="itad", external_id="definitive"
    )
    assert result.game.id != original.id
    assert result.possible_duplicates


@pytest.mark.asyncio
async def test_store_resolver_exact_name_maps_and_unknown_store_stays_provider_scoped() -> None:
    repository = FakeStoreRepository()
    known = Store(id=uuid4(), canonical_key="steam", name="Steam", is_active=True)
    repository.match_by_name = [known]
    repository.stores.append(known)
    resolver = StoreIdentityResolver(repository)
    result = await resolver.resolve(NormalizedStore("itad", "61", "Steam", "US", True))
    assert result.store.id == known.id
    assert result.match_method == "exact_store_name"

    repository.match_by_name = []
    second = await resolver.resolve(
        NormalizedStore("other-provider", "same-id", "Steam", "US", True)
    )
    assert second.store.canonical_key.startswith("source:other-provider:us:")
    assert second.store.id != known.id


@pytest.mark.asyncio
async def test_deal_upsert_records_first_price_and_skips_identical_poll_observation() -> None:
    deal_repo = FakeDealRepository()
    observations = FakeObservationRepository()
    upserter = DealUpserter(
        FakeSession(), deal_repository=deal_repo, observation_repository=observations
    )
    game_id, store_id = uuid4(), uuid4()
    first = await upserter.upsert(
        normalized_deal(), game_id=game_id, store_id=store_id, observed_at=NOW
    )
    second = await upserter.upsert(
        normalized_deal(),
        game_id=game_id,
        store_id=store_id,
        observed_at=NOW + timedelta(minutes=30),
    )
    assert first.created and first.price_changed and first.observation_created
    assert not second.created and not second.price_changed and not second.observation_created
    assert first.deal.id == second.deal.id
    assert first.deal.campaign_started_at == NOW
    assert len(observations.added) == 1


@pytest.mark.asyncio
async def test_deal_upsert_tracks_price_change_and_reactivation_campaign() -> None:
    deal_repo = FakeDealRepository()
    observations = FakeObservationRepository()
    upserter = DealUpserter(
        FakeSession(), deal_repository=deal_repo, observation_repository=observations
    )
    game_id, store_id = uuid4(), uuid4()
    first = await upserter.upsert(
        normalized_deal(), game_id=game_id, store_id=store_id, observed_at=NOW
    )
    changed = await upserter.upsert(
        normalized_deal(current_price=Decimal("2.00"), discount_percent=90),
        game_id=game_id,
        store_id=store_id,
        observed_at=NOW + timedelta(hours=1),
    )
    assert changed.price_changed and changed.observation_created
    assert changed.deal.last_price_change_at == NOW + timedelta(hours=1)
    changed.deal.is_active = False
    returned = await upserter.upsert(
        normalized_deal(current_price=Decimal("2.00"), discount_percent=90),
        game_id=game_id,
        store_id=store_id,
        observed_at=NOW + timedelta(days=40),
    )
    assert returned.reactivated
    assert returned.deal.campaign_started_at == NOW + timedelta(days=40)
    returned.deal.is_active = True
    returned.deal.expires_at = NOW - timedelta(minutes=1)
    expired_return = await upserter.upsert(
        normalized_deal(current_price=Decimal("2.00"), discount_percent=90),
        game_id=game_id,
        store_id=store_id,
        observed_at=NOW + timedelta(days=80),
    )
    assert expired_return.reactivated
    assert expired_return.deal.campaign_started_at == NOW + timedelta(days=80)
    assert len(observations.added) == 2
    assert first.deal.id == expired_return.deal.id


@pytest.mark.asyncio
async def test_lower_priority_source_is_observed_without_replacing_primary_offer() -> None:
    deal_repo = FakeDealRepository()
    observations = FakeObservationRepository()
    upserter = DealUpserter(
        FakeSession(), deal_repository=deal_repo, observation_repository=observations
    )
    game_id, store_id = uuid4(), uuid4()
    await upserter.upsert(normalized_deal(), game_id=game_id, store_id=store_id, observed_at=NOW)
    result = await upserter.upsert(
        normalized_deal(
            provider="cheapshark",
            provider_game_id="cs-game",
            provider_deal_id="cs-deal",
            current_price=Decimal("3.00"),
            discount_percent=85,
            deal_url="https://store.example/cheapshark",
        ),
        game_id=game_id,
        store_id=store_id,
        observed_at=NOW + timedelta(minutes=5),
    )
    assert result.deal.provider == "itad"
    assert result.deal.current_price == Decimal("4.99")
    assert not result.price_changed
    assert result.observation_created
    assert observations.added[-1].provider == "cheapshark"
    assert observations.added[-1].deal_url == "https://store.example/cheapshark"


@pytest.mark.asyncio
async def test_regular_deal_upserter_rejects_100_percent_and_non_game_records() -> None:
    upserter = DealUpserter(FakeSession(), deal_repository=FakeDealRepository())
    with pytest.raises(InvalidRegularDealError, match="promotion classification"):
        await upserter.upsert(
            normalized_deal(discount_percent=100, current_price=Decimal("0")),
            game_id=uuid4(),
            store_id=uuid4(),
        )
    with pytest.raises(InvalidRegularDealError, match="full-game"):
        await upserter.upsert(
            normalized_deal(product_type="dlc"), game_id=uuid4(), store_id=uuid4()
        )


def test_notification_fingerprint_deduplicates_campaign_updates_but_distinguishes_campaigns() -> (
    None
):
    base = {
        "game_id": uuid4(),
        "store_id": uuid4(),
        "region": "US",
        "currency": "USD",
        "campaign_started_at": NOW,
    }
    first = deal_event_fingerprint(**base)
    same = deal_event_fingerprint(**base)
    later = deal_event_fingerprint(**{**base, "campaign_started_at": NOW + timedelta(days=30)})
    other_store = deal_event_fingerprint(**{**base, "store_id": uuid4()})
    assert first == same
    assert first != later
    assert first != other_store


def test_promotion_fingerprint_uses_canonical_ids_and_period_not_provider() -> None:
    game_id, store_id = uuid4(), uuid4()
    values = {
        "promotion_type": PromotionType.FREE_TO_KEEP,
        "title": "Free Game",
        "claim_url": "https://store.example/free",
        "starts_at": NOW,
        "ends_at": NOW + timedelta(days=7),
        "game_id": game_id,
        "store_id": store_id,
    }
    first = Promotion(id=uuid4(), provider="gamerpower", provider_promotion_id="1", **values)
    second = Promotion(id=uuid4(), provider="epic", provider_promotion_id="99", **values)
    repeated = Promotion(
        id=uuid4(),
        provider="epic",
        provider_promotion_id="99",
        **{**values, "starts_at": NOW + timedelta(days=30)},
    )
    assert promotion_event_fingerprint(first) == promotion_event_fingerprint(second)
    assert promotion_event_fingerprint(first) != promotion_event_fingerprint(repeated)


def user_and_preferences(**overrides) -> tuple[User, UserPreference]:
    user = User(id=uuid4(), telegram_user_id=101, telegram_chat_id=101, is_active=True)
    values = {
        "id": uuid4(),
        "user_id": user.id,
        "region": "US",
        "currency": "USD",
        "minimum_discount_percent": 75,
        "notify_major_deals": True,
        "notify_free_to_keep": True,
        "notify_free_weekends": True,
        "notify_historical_lows": True,
        "notify_permanent_free": False,
        "notify_mature_games": True,
        "notifications_paused": False,
    }
    values.update(overrides)
    return user, UserPreference(**values)


def test_deal_eligibility_applies_threshold_store_region_currency_and_mature_settings() -> None:
    user, preference = user_and_preferences()
    policy = EligibilityPolicy()
    assert policy.deal_for_user(
        normalized_deal(), user=user, preferences=preference, now=NOW
    ).eligible
    assert not policy.deal_for_user(
        normalized_deal(discount_percent=74), user=user, preferences=preference, now=NOW
    ).eligible
    assert not policy.deal_for_user(
        normalized_deal(is_region_verified=False), user=user, preferences=preference, now=NOW
    ).eligible
    assert not policy.deal_for_user(
        normalized_deal(is_adult=True),
        user=user,
        preferences=user_and_preferences(notify_mature_games=False)[1],
        now=NOW,
    ).eligible


def test_promotion_eligibility_never_sends_unverified_and_respects_type_switches() -> None:
    user, preference = user_and_preferences()
    policy = EligibilityPolicy()
    candidate = PromotionCandidate(
        title="Game",
        promotion_type=PromotionType.FREE_TO_KEEP,
        verification_status=VerificationStatus.UNVERIFIED,
        claim_url="https://store.example/game",
        provider="gamerpower",
        product_type="game",
        is_active=True,
    )
    assert not policy.promotion_for_user(
        candidate, user=user, preferences=preference, now=NOW
    ).eligible
    asserted = replace(
        candidate,
        verification_status=VerificationStatus.PROVIDER_ASSERTED,
        region="US",
        is_region_verified=True,
    )
    assert policy.promotion_for_user(asserted, user=user, preferences=preference, now=NOW).eligible
    paused = user_and_preferences(notify_free_to_keep=False)[1]
    assert not policy.promotion_for_user(asserted, user=user, preferences=paused, now=NOW).eligible


@pytest.mark.asyncio
async def test_notification_planner_creates_idempotent_pending_event() -> None:
    user, preferences = user_and_preferences()
    game = Game(id=uuid4(), title="Example Game", normalized_title="example game", is_adult=False)
    store = Store(id=uuid4(), canonical_key="steam", name="Steam", is_active=True)
    deal = Deal(
        id=uuid4(),
        game_id=game.id,
        store_id=store.id,
        provider="itad",
        provider_deal_id="deal-1",
        deal_url="https://store.example/deal",
        original_price=Decimal("19.99"),
        current_price=Decimal("4.99"),
        currency="USD",
        discount_percent=75,
        region="US",
        is_region_verified=True,
        is_active=True,
        campaign_started_at=NOW,
        expires_at=NOW + timedelta(days=2),
    )
    repository = FakeOutboxRepository()
    planner = NotificationEventPlanner(repository)
    recipient = NotificationRecipient(user, preferences)
    event = planner.make_deal_event(
        deal=deal,
        game=game,
        store=store,
        recipient=recipient,
        now=NOW,
        historical_low_label="Lowest price observed in available history",
    )
    assert event is not None
    assert event.payload_json["historical_low"] == "Lowest price observed in available history"
    assert event.status == NotificationStatus.PENDING
    assert event.next_attempt_at == NOW
    deal.current_price = Decimal("2.00")
    deal.discount_percent = 90
    updated_event = planner.make_deal_event(
        deal=deal, game=game, store=store, recipient=recipient, now=NOW + timedelta(hours=1)
    )
    assert updated_event is not None
    assert updated_event.event_fingerprint == event.event_fingerprint
    assert await planner.enqueue([event, updated_event]) == 1
    assert len(repository.events) == 1


def test_historical_low_labels_incomplete_history_conservatively() -> None:
    game_id, store_id = uuid4(), uuid4()
    prior = PriceObservation(
        game_id=game_id,
        store_id=store_id,
        provider="itad",
        region="US",
        currency="USD",
        original_price=Decimal("19.99"),
        current_price=Decimal("5.00"),
        discount_percent=75,
        observed_at=NOW - timedelta(days=90),
    )
    result = assess_store_historical_low(
        current_price=Decimal("4.99"),
        observations=[prior],
        game_id=game_id,
        store_id=store_id,
        region="US",
        currency="USD",
        checked_at=NOW,
    )
    assert result.is_historical_low
    assert result.label == "Lowest price observed in available history"
    assert result.scope == "same_store"
    complete = assess_store_historical_low(
        current_price=Decimal("4.99"),
        observations=[prior],
        game_id=game_id,
        store_id=store_id,
        region="US",
        currency="USD",
        history_complete=True,
        checked_at=NOW,
    )
    assert complete.label == "Historical low at this store"
    current_observation = PriceObservation(
        game_id=game_id,
        store_id=store_id,
        provider="itad",
        region="US",
        currency="USD",
        original_price=Decimal("19.99"),
        current_price=Decimal("4.99"),
        discount_percent=75,
        observed_at=NOW,
    )
    without_prior_history = assess_store_historical_low(
        current_price=Decimal("4.99"),
        observations=[current_observation],
        game_id=game_id,
        store_id=store_id,
        region="US",
        currency="USD",
        checked_at=NOW,
    )
    assert not without_prior_history.is_historical_low


def test_deal_campaign_and_provider_provenance_columns_exist() -> None:
    assert "campaign_started_at" in Deal.__table__.c
    assert "deal_url" in PriceObservation.__table__.c
    constraints = {constraint.name for constraint in Deal.__table__.constraints}
    assert "uq_deals_canonical_offer" in constraints


@pytest.mark.asyncio
async def test_postgres_outbox_insert_uses_unique_fingerprint_conflict_target() -> None:
    from sqlalchemy.dialects import postgresql

    from app.database.repositories.notifications import NotificationEventRepository

    class RecordingSession:
        statement = None

        async def scalar(self, statement):
            self.statement = statement
            return None

    session = RecordingSession()
    event = NotificationEvent(
        recipient_id=uuid4(),
        event_type="DEAL",
        event_fingerprint="deal:v1:test",
        payload_json={"game_title": "A Game"},
        status=NotificationStatus.PENDING,
        attempt_count=0,
    )
    assert not await NotificationEventRepository(session).insert_if_new(event)
    sql = str(session.statement.compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT ON CONSTRAINT uq_notification_recipient_fingerprint DO NOTHING" in sql
