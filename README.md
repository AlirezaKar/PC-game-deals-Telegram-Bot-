# PC Game Deals Telegram Bot

A self-hosted Telegram bot for aggregating PC game discounts and free promotions across multiple storefronts. The implementation is being built incrementally from the attached specification.

## Current status: Phases 0–5 implemented

The repository includes validated settings and JSON logging, async SQLAlchemy/Alembic/PostgreSQL infrastructure, provider-neutral domain values, and persistence models/repositories for core game, store, user, offer, observation, promotion, and outbox records. Provider adapters cover IsThereAnyDeal deals/prices/history, GamerPower PC giveaways, and defensive Epic promotions. Phase 4 adds conservative title/ID resolution, store mapping, canonical current-offer upserts, change-only price observations with source URLs, campaign-based re-alert fingerprints, user eligibility rules, same-store historical-low wording, and PostgreSQL idempotent outbox planning. Fuzzy matches are suggestions only. Phase 5 adds private-chat-only Telegram commands, per-update database transactions, local database browsing and preferences, and a long-polling runtime. Bot handlers do not call provider APIs; provider search remains disabled until an endpoint is verified. The notification outbox is planned but not yet delivered by a background worker.

## Local setup

Requires Python 3.12+ and Docker Compose.

```bash
cp .env.example .env
# Set DATABASE_URL to postgresql+asyncpg://gamebot:change-me-local-only@localhost:5432/gamebot
docker compose up -d db
python -m venv .venv
. .venv/bin/activate
pip install -e . --no-deps
pip install -r requirements.lock
alembic upgrade head
python -m app.main health
pytest
ruff check .
ruff format --check .
```

The default database credentials are for local development only. Use a unique strong password for deployment. Set `ITAD_API_KEY` in `.env` to enable live ITAD calls; the API key is sent only in the `ITAD-API-Key` request header. Secrets belong in an untracked `.env` file or a deployment secret store, never in Git.

## Commands

- `python -m app.main health` — checks the PostgreSQL connection and exits nonzero when unhealthy.
- `python -m app.main bot` — starts the Telegram long-polling bot; requires `TELEGRAM_BOT_TOKEN` and an upgraded database.
- `alembic upgrade head` — applies migrations.

The bot supports `/start`, `/help`, `/deals` (with pagination), `/freegames`, `/weekends`, `/settings`, `/stores`, `/search`, `/wishlist`, `/wishlist_add`, `/wishlist_remove`, `/stats`, `/pause`, and `/resume`. New users receive the configured region, currency, timezone, and minimum discount defaults. Deal and promotion listings use synchronized local records only. `/search` only searches the local catalogue, and ambiguous wishlist titles are rejected rather than guessed. Free-to-keep and Free Weekend access are shown as separate categories; unverified promotion candidates are labeled and never presented as confirmed offers. Settings currently expose discount thresholds and notification toggles; region, currency, and timezone are initialized from environment defaults and are not yet editable in chat.

See the implementation specification for the planned product behavior, provider policies, and deployment requirements.
