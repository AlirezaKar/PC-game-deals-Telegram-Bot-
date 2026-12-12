"""Fixture-backed ITAD adapter and HTTP contract tests; no live API dependency."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.domain.provider_models import DealQuery
from app.providers.base import ProviderHTTPError, ProviderRateLimitError, ProviderSchemaError
from app.providers.itad.adapter import ITADProvider
from app.providers.itad.client import ITADClient

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


def make_provider(handler: Any) -> tuple[ITADProvider, httpx.AsyncClient]:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = ITADClient("test-secret-key", base_url="https://itad.test", http_client=http)
    return ITADProvider(client), http


@pytest.mark.asyncio
async def test_fetch_deals_posts_country_filter_and_maps_only_full_game() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=fixture("itad_deals_page.json"))

    provider, http = make_provider(handler)
    try:
        deals = await provider.fetch_deals(DealQuery())
    finally:
        await http.aclose()

    assert len(deals) == 1
    deal = deals[0]
    assert deal.game_title == "Example Game"
    assert deal.provider_game_id == "game-uuid-1"
    assert deal.provider_store_id == "61"
    assert deal.original_price == Decimal("19.99")
    assert deal.current_price == Decimal("4.99")
    assert deal.discount_percent == 75
    assert deal.is_region_verified is True
    assert deal.expires_at == datetime(2026, 12, 20, 23, 59, 59, tzinfo=UTC)
    assert seen[0].method == "POST"
    assert seen[0].url.path == "/deals/v2"
    assert seen[0].headers["ITAD-API-Key"] == "test-secret-key"
    assert json.loads(seen[0].content) == {
        "country": "US",
        "offset": 0,
        "limit": 200,
        "sort": "-cut",
        "nondeals": False,
        "mature": True,
        "filter": {"cut": {"min": 75, "max": None}},
    }


@pytest.mark.asyncio
async def test_fetch_deal_pages_honors_has_more_and_offset() -> None:
    requests: list[httpx.Request] = []
    page_one = fixture("itad_deals_page.json")
    page_one["list"] = page_one["list"][:1]
    page_one["hasMore"] = True
    page_two = fixture("itad_deals_page.json")
    page_two["list"] = page_two["list"][:1]
    page_two["hasMore"] = False

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        body = json.loads(request.content)
        return httpx.Response(200, json=page_one if body["offset"] == 0 else page_two)

    provider, http = make_provider(handler)
    try:
        deals = await provider.fetch_all_deals(DealQuery(limit=1), max_pages=3)
    finally:
        await http.aclose()

    assert len(deals) == 2
    assert [json.loads(request.content)["offset"] for request in requests] == [0, 1]


@pytest.mark.asyncio
async def test_fetch_stores_maps_catalogue_and_active_flag_alias() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/service/shops/v1"
        assert request.url.params["country"] == "US"
        return httpx.Response(200, json=fixture("itad_shops.json"))

    provider, http = make_provider(handler)
    try:
        stores = await provider.fetch_stores("us")
    finally:
        await http.aclose()

    assert [(store.provider_store_id, store.name, store.is_active) for store in stores] == [
        ("61", "Example Store", True),
        ("62", "Another Store", False),
    ]


@pytest.mark.asyncio
async def test_fetch_prices_batches_at_200_and_marks_currency_fallback_unverified() -> None:
    request_lengths: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        request_lengths.append(len(body))
        response = fixture("itad_prices.json")
        response[0]["id"] = body[0]
        return httpx.Response(200, json=response)

    provider, http = make_provider(handler)
    try:
        prices = await provider.fetch_prices([f"game-{index}" for index in range(201)], "US")
    finally:
        await http.aclose()

    assert request_lengths == [200, 1]
    assert len(prices) == 4
    assert prices[0].currency == "USD" and prices[0].is_region_verified
    assert prices[1].currency == "EUR" and not prices[1].is_region_verified


@pytest.mark.asyncio
async def test_fetch_prices_can_filter_store_ids() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=fixture("itad_prices.json"))

    provider, http = make_provider(handler)
    try:
        prices = await provider.fetch_prices(["game-uuid-1"], "US", shop_ids=[62])
    finally:
        await http.aclose()
    assert len(prices) == 1
    assert prices[0].provider_store_id == "62"


@pytest.mark.asyncio
async def test_fetch_history_parses_timezone_and_respects_since() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=fixture("itad_history.json"))

    provider, http = make_provider(handler)
    since = datetime(2026, 1, 1, tzinfo=UTC)
    try:
        history = await provider.fetch_price_history("game-uuid-1", "US", since)
    finally:
        await http.aclose()
    assert history[0].price == Decimal("4.99")
    assert history[0].currency == "USD"
    assert history[0].observed_at.tzinfo == UTC
    assert seen[0].url.params["since"] == "2026-01-01T00:00:00Z"


@pytest.mark.asyncio
async def test_game_search_fails_closed_until_api_endpoint_is_verified() -> None:
    from app.providers.base import ProviderCapabilityError

    def handler(_: httpx.Request) -> httpx.Response:
        raise AssertionError("unverified search endpoint must not be called")

    provider, http = make_provider(handler)
    try:
        with pytest.raises(ProviderCapabilityError):
            await provider.lookup_game("Example Game")
    finally:
        await http.aclose()
    assert not provider.capabilities.interactive_search


@pytest.mark.asyncio
async def test_http_429_returns_retry_after_without_retry_loop() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": "12"})

    provider, http = make_provider(handler)
    try:
        with pytest.raises(ProviderRateLimitError) as error:
            await provider.client.get_json("service/shops/v1")
    finally:
        await http.aclose()
    assert error.value.retry_after_seconds == 12
    assert calls == 1


@pytest.mark.asyncio
async def test_transient_server_error_retries_with_bounded_backoff() -> None:
    calls = 0
    delays: list[float] = []

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503) if calls == 1 else httpx.Response(200, json={"list": []})

    async def sleep(delay: float) -> None:
        delays.append(delay)

    raw_http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = ITADClient(
        "test-secret-key",
        base_url="https://itad.test",
        http_client=raw_http,
        sleep=sleep,
        random_between=lambda low, high: 1.0,
    )
    try:
        assert await client.get_json("service/shops/v1") == {"list": []}
    finally:
        await raw_http.aclose()
    assert calls == 2
    assert delays == [0.5]


@pytest.mark.asyncio
async def test_http_errors_do_not_include_api_key() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="private response body")

    provider, http = make_provider(handler)
    try:
        with pytest.raises(ProviderHTTPError) as error:
            await provider.client.get_json("service/shops/v1")
    finally:
        await http.aclose()
    assert "test-secret-key" not in str(error.value)
    assert "private response body" not in str(error.value)


@pytest.mark.asyncio
async def test_malformed_required_deal_fields_fail_closed() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"list": [{"title": "Missing IDs"}]})

    provider, http = make_provider(handler)
    try:
        with pytest.raises(ProviderSchemaError):
            await provider.fetch_deals(DealQuery())
    finally:
        await http.aclose()


@pytest.mark.asyncio
async def test_non_https_provider_link_is_rejected() -> None:
    payload = fixture("itad_deals_page.json")
    payload["list"][0]["deal"]["url"] = "http://unsafe.example/deal"

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    provider, http = make_provider(handler)
    try:
        with pytest.raises(ProviderSchemaError):
            await provider.fetch_deals(DealQuery())
    finally:
        await http.aclose()


@pytest.mark.asyncio
async def test_currency_mismatch_marks_deal_region_unverified() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=fixture("itad_deals_page.json"))

    provider, http = make_provider(handler)
    try:
        deals = await provider.fetch_deals(DealQuery(currency="CAD"))
    finally:
        await http.aclose()
    assert deals[0].is_region_verified is False


@pytest.mark.asyncio
async def test_http_date_retry_after_is_parsed() -> None:
    from email.utils import format_datetime

    retry_time = datetime.now(UTC).replace(microsecond=0)
    value = ITADClient._parse_retry_after(format_datetime(retry_time))
    assert value is not None
    assert value >= 0
    assert value < 2


@pytest.mark.asyncio
async def test_response_size_is_bounded() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": ["too much"]})

    provider, http = make_provider(handler)
    provider.client.max_response_bytes = 5
    try:
        with pytest.raises(ProviderSchemaError, match="size limit"):
            await provider.client.get_json("test")
    finally:
        await http.aclose()


@pytest.mark.asyncio
async def test_empty_prices_are_safe_and_make_no_requests() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise AssertionError("empty game ID list should not make a request")

    provider, http = make_provider(handler)
    try:
        assert await provider.fetch_prices([], "US") == []
    finally:
        await http.aclose()


@pytest.mark.asyncio
async def test_missing_product_type_is_not_assumed_to_be_a_full_game() -> None:
    payload = fixture("itad_deals_page.json")
    del payload["list"][0]["type"]

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    provider, http = make_provider(handler)
    try:
        deals = await provider.fetch_deals(DealQuery())
    finally:
        await http.aclose()
    assert deals == []


@pytest.mark.asyncio
async def test_invalid_optional_timestamp_fails_closed() -> None:
    payload = fixture("itad_deals_page.json")
    payload["list"][0]["deal"]["expiry"] = "not-a-date"

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    provider, http = make_provider(handler)
    try:
        with pytest.raises(ProviderSchemaError):
            await provider.fetch_deals(DealQuery())
    finally:
        await http.aclose()
