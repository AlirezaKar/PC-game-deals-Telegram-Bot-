"""Tests for the Phase 0 project foundation."""

import json
import logging

import pytest
from pydantic import ValidationError

from app.config.logging import JsonFormatter
from app.config.settings import Settings


def test_settings_defaults_follow_product_defaults() -> None:
    settings = Settings(_env_file=None)
    assert settings.region == "US"
    assert settings.currency == "USD"
    assert settings.min_discount_percent == 75
    assert settings.default_timezone == "UTC"


def test_settings_normalize_codes_and_reject_invalid_discount() -> None:
    settings = Settings(_env_file=None, region="us", currency="usd")
    assert settings.region == "US"
    assert settings.currency == "USD"
    with pytest.raises(ValidationError):
        Settings(_env_file=None, min_discount_percent=101)


def test_settings_reject_insecure_itad_base_urls() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, itad_api_base_url="http://api.example.test")


def test_settings_validate_connection_pool_configuration() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, http_max_connections=2, http_max_keepalive_connections=3)


def test_json_log_formatter_emits_context() -> None:
    record = logging.LogRecord("test", logging.INFO, "", 0, "ready", (), None)
    record.service = "health"
    record.status = "healthy"
    rendered = JsonFormatter().format(record)
    payload = json.loads(rendered)
    assert payload["message"] == "ready"
    assert payload["service"] == "health"
    assert payload["status"] == "healthy"
