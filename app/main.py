"""Application entry point and database health command."""

import argparse
import asyncio
import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.config.logging import configure_logging
from app.config.settings import get_settings

logger = logging.getLogger(__name__)


async def check_database(engine: AsyncEngine) -> bool:
    """Return whether the configured database accepts a trivial query."""

    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        return True
    except Exception as error:
        # Avoid logging driver exception text, which can contain connection details.
        logger.error(
            "Database health check failed",
            extra={"service": "health", "status": "error", "error_type": type(error).__name__},
        )
        return False


async def run_health_check() -> int:
    settings = get_settings()
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    try:
        healthy = await check_database(engine)
        logger.info(
            "Database health check",
            extra={"service": "health", "status": "healthy" if healthy else "unhealthy"},
        )
        return 0 if healthy else 1
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="PC game deals Telegram bot")
    parser.add_argument("command", choices=("health", "bot", "worker"), help="command to run")
    args = parser.parse_args()
    configure_logging(get_settings().log_level)
    if args.command == "health":
        raise SystemExit(asyncio.run(run_health_check()))
    if args.command == "bot":
        from app.bot.bot import run_bot

        asyncio.run(run_bot())
    else:
        from app.services.worker import run_worker

        asyncio.run(run_worker())


if __name__ == "__main__":
    main()
