"""Long-running scheduler for provider synchronization and outbox delivery."""

import asyncio
import logging
from datetime import UTC, datetime

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config.settings import Settings, get_settings
from app.database.session import create_engine
from app.providers.epic.adapter import EpicPromotionsProvider
from app.providers.gamerpower.adapter import GamerPowerProvider
from app.providers.itad.adapter import ITADProvider
from app.services.ingestion import ProviderSyncRunner
from app.services.notification_delivery import NotificationDeliveryWorker

logger = logging.getLogger(__name__)


def build_providers(settings: Settings) -> dict[str, object]:
    """Construct only enabled providers with configured credentials."""

    providers: dict[str, object] = {}
    if settings.enable_itad and settings.itad_api_key:
        providers["itad"] = ITADProvider.from_settings(settings)
    elif settings.enable_itad:
        logger.warning(
            "ITAD polling disabled because ITAD_API_KEY is not configured",
            extra={"service": "worker", "provider": "itad", "status": "disabled"},
        )
    if settings.enable_gamerpower:
        providers["gamerpower"] = GamerPowerProvider.from_settings(settings)
    if settings.enable_epic:
        providers["epic"] = EpicPromotionsProvider.from_settings(settings)
        logger.warning(
            "Epic polling is enabled for an undocumented endpoint; monitor schema errors",
            extra={"service": "worker", "provider": "epic", "status": "experimental"},
        )
    return providers


async def run_worker(settings: Settings | None = None) -> None:
    """Run bounded provider polling and notification delivery until shutdown."""

    config = settings or get_settings()
    if config.telegram_bot_token is None:
        raise ValueError("TELEGRAM_BOT_TOKEN must be configured to run the worker")
    bot = Bot(
        token=config.telegram_bot_token.get_secret_value(),
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    engine = create_engine(config)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    providers = build_providers(config)
    sync_runner = ProviderSyncRunner(session_factory, config, providers)
    delivery = NotificationDeliveryWorker(session_factory, bot, config)
    if not providers:
        logger.warning(
            "No provider adapters are enabled; the worker will only drain queued notifications",
            extra={"service": "worker", "status": "no_providers"},
        )
    try:
        while True:
            for provider, interval in _provider_intervals(config).items():
                if provider not in providers:
                    continue
                try:
                    if await sync_runner.is_due(provider, interval, _utcnow()):
                        await sync_runner.run_provider(provider)
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    logger.error(
                        "Provider scheduling check failed",
                        extra={
                            "service": "worker",
                            "provider": provider,
                            "error_type": type(error).__name__,
                        },
                    )
            try:
                await delivery.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.error(
                    "Notification outbox pass failed",
                    extra={"service": "worker", "error_type": type(error).__name__},
                )
            await asyncio.sleep(config.worker_tick_seconds)
    finally:
        for provider in providers.values():
            await provider.close()
        await bot.session.close()
        await engine.dispose()


def _provider_intervals(settings: Settings) -> dict[str, int]:
    return {
        "itad": settings.itad_poll_interval_seconds,
        "gamerpower": settings.gamerpower_poll_interval_seconds,
        "epic": settings.epic_poll_interval_seconds,
    }


def _utcnow() -> datetime:
    return datetime.now(UTC)
