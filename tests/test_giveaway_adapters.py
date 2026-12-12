"""Fixture-based tests for GamerPower and Epic promotion discovery."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.domain.enums import PromotionType, VerificationStatus
from app.providers.base import ProviderSchemaError
from app.providers.epic.adapter import EpicPromotionsProvider
from app.providers.gamerpower.adapter import GamerPowerProvider
from app.providers.public_http import PublicJSONClient

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


FIXED_NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


def make_public_client(base_url: str, handler: Any) -> tuple[PublicJSONClient, httpx.AsyncClient]:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = PublicJSONClient(base_url, http_client=http)
    return client, http


@pytest.mark.asyncio
async def test_gamerpower_filters_pc_and_game_records_without_guess_query_params() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=fixture("gamerpower_giveaways.json"))

    client, http = make_public_client("https://gamerpower.test/api", handler)
    provider = GamerPowerProvider(client, clock=lambda: FIXED_NOW)
    try:
        candidates = await provider.fetch_giveaways()
    finally:
        await http.aclose()

    assert len(candidates) == 3
    assert {item.provider_promotion_id for item in candidates} == {"701", "702", "703"}
    assert requests[0].method == "GET"
    assert requests[0].url.path == "/api/giveaways"
    assert requests[0].url.query == b""
    permanent = candidates[0]
    assert permanent.promotion_type == PromotionType.FREE_TO_KEEP
    assert permanent.verification_status == VerificationStatus.PROVIDER_ASSERTED
    assert permanent.store_name == "Steam"
    assert permanent.is_active
    assert not permanent.is_region_verified
    unclear = candidates[1]
    assert unclear.verification_status == VerificationStatus.UNVERIFIED
    weekend = candidates[2]
    assert weekend.promotion_type == PromotionType.FREE_WEEKEND
    assert weekend.verification_status == VerificationStatus.PROVIDER_ASSERTED


@pytest.mark.asyncio
async def test_gamerpower_local_filters_and_expired_offer_filter() -> None:
    payload = fixture("gamerpower_giveaways.json")
    payload[0]["end_date"] = "2026-12-12 11:59:00"

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    client, http = make_public_client("https://gamerpower.test/api", handler)
    provider = GamerPowerProvider(client, clock=lambda: FIXED_NOW)
    try:
        results = await provider.fetch_giveaways(platforms=["PC"], giveaway_type="Game")
    finally:
        await http.aclose()
    assert {item.provider_promotion_id for item in results} == {"702", "703"}


@pytest.mark.asyncio
async def test_gamerpower_empty_status_envelope_is_empty_list() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": 0, "message": "No giveaways found"})

    client, http = make_public_client("https://gamerpower.test/api", handler)
    try:
        assert await GamerPowerProvider(client).fetch_giveaways() == []
    finally:
        await http.aclose()


@pytest.mark.asyncio
async def test_gamerpower_malformed_top_level_fails_with_schema_error() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"unexpected": "shape"})

    client, http = make_public_client("https://gamerpower.test/api", handler)
    try:
        with pytest.raises(ProviderSchemaError):
            await GamerPowerProvider(client).fetch_giveaways()
    finally:
        await http.aclose()


@pytest.mark.asyncio
async def test_epic_requests_explicit_locale_and_country_and_classifies_separately() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=fixture("epic_promotions.json"))

    client, http = make_public_client("https://epic.test", handler)
    provider = EpicPromotionsProvider(
        endpoint_url="https://epic.test/freeGamesPromotions",
        client=client,
        locale="en-US",
        country="US",
        allow_countries="US",
        clock=lambda: FIXED_NOW,
    )
    try:
        candidates = await provider.fetch_promotions()
    finally:
        await http.aclose()

    assert len(candidates) == 3
    assert requests[0].url.path == "/freeGamesPromotions"
    assert requests[0].url.params["locale"] == "en-US"
    assert requests[0].url.params["country"] == "US"
    assert requests[0].url.params["allowCountries"] == "US"
    current, upcoming, weekend = candidates
    assert current.promotion_type == PromotionType.FREE_TO_KEEP
    assert current.verification_status == VerificationStatus.UNVERIFIED
    assert current.is_active and not current.is_upcoming
    assert current.is_region_verified
    assert upcoming.verification_status == VerificationStatus.VERIFIED
    assert upcoming.is_upcoming and not upcoming.is_active
    assert weekend.promotion_type == PromotionType.FREE_WEEKEND
    assert weekend.verification_status == VerificationStatus.PROVIDER_ASSERTED


@pytest.mark.asyncio
async def test_epic_zero_price_without_paid_price_or_window_is_not_emitted() -> None:
    payload = fixture("epic_promotions.json")
    payload["data"]["Catalog"]["searchStore"]["elements"] = [
        payload["data"]["Catalog"]["searchStore"]["elements"][4]
    ]

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    client, http = make_public_client("https://epic.test", handler)
    provider = EpicPromotionsProvider(
        endpoint_url="https://epic.test/freeGamesPromotions",
        client=client,
        clock=lambda: FIXED_NOW,
    )
    try:
        assert await provider.fetch_promotions() == []
    finally:
        await http.aclose()


@pytest.mark.asyncio
async def test_epic_schema_change_is_reported_not_silently_ignored() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": {"renamedCatalog": {}}})

    client, http = make_public_client("https://epic.test", handler)
    provider = EpicPromotionsProvider(
        endpoint_url="https://epic.test/freeGamesPromotions", client=client
    )
    try:
        with pytest.raises(ProviderSchemaError):
            await provider.fetch_promotions()
        health = await provider.health_check()
    finally:
        await http.aclose()
    assert health.status.value == "SCHEMA_ERROR"


@pytest.mark.asyncio
async def test_epic_rejects_non_https_endpoint_url() -> None:
    with pytest.raises(ValueError, match="HTTPS"):
        EpicPromotionsProvider(endpoint_url="http://epic.test/freeGamesPromotions")
