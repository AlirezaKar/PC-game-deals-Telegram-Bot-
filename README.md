# PC Game Deals Telegram Bot

A self-hosted Telegram bot for aggregating PC game discounts and free promotions across multiple storefronts. The implementation is being built incrementally from the attached specification.

## Current status

The application includes async PostgreSQL persistence, conservative multi-provider adapters, normalization and identity resolution, regional deal eligibility, promotion classification, a bounded periodic ingestion worker, Telegram commands, and an idempotent notification outbox with retrying delivery. Fuzzy title matches are suggestions only; ambiguous or unsupported promotion evidence is not sent as confirmed. The Telegram bot is private-chat-only and reads synchronized local records; provider calls are isolated in the worker. When enabled and configured, ITAD and GamerPower polling use conservative six-hour defaults; ITAD pagination is capped at five pages per configured region/currency. Epic polling is opt-in because its storefront endpoint is undocumented and may change. Promotions without verified region evidence remain browse-only. Notifications are at-least-once: a process crash after Telegram accepts a message but before the database records success can cause a duplicate.

## Setup and run

Requires Python 3.12+ and Docker Compose. Create `.env` from the example and set a private BotFather token plus a strong URL-safe database password. `POSTGRES_PASSWORD` and the password embedded in `DATABASE_URL` must match. The example values are for local development only.

```bash
cp .env.example .env
# Edit .env: set TELEGRAM_BOT_TOKEN and replace POSTGRES_PASSWORD and DATABASE_URL password.
docker compose build
docker compose up -d db
# Apply migrations inside the built app image.
docker compose run --rm --entrypoint alembic bot upgrade head
docker compose up -d bot worker
docker compose logs -f bot worker
```

For a local Python install instead of containerizing the app:

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e . --no-deps
pip install -r requirements.lock
docker compose up -d db
alembic upgrade head
python -m app.main health
python -m app.main bot       # Telegram command interface
python -m app.main worker    # provider polling and notification delivery
```

Set `ITAD_API_KEY` to enable ITAD ingestion; the key is sent only in the `ITAD-API-Key` header. `INGESTION_REGIONS` optionally configures up to five `REGION:CURRENCY` pairs, for example `US:USD,CA:CAD`; by default only `REGION`/`CURRENCY` are synchronized. The `/region` command only accepts configured pairs. Provider intervals are configurable but cannot be set below one hour. Epic polling defaults off because its endpoint is undocumented; opt in with `ENABLE_EPIC=true` only if you accept that compatibility risk. Secrets belong in `.env` or a deployment secret store, never in Git.

## Commands

- `python -m app.main health` — checks the PostgreSQL connection and exits nonzero when unhealthy.
- `python -m app.main bot` — starts Telegram command polling; requires `TELEGRAM_BOT_TOKEN` and an upgraded database.
- `python -m app.main worker` — runs bounded provider polling and drains the notification outbox.
- `alembic upgrade head` — applies migrations.

The bot supports `/start`, `/help`, `/deals` (with pagination), `/freegames`, `/weekends`, `/settings`, `/region`, `/timezone`, `/stores`, `/search`, `/wishlist`, `/wishlist_add`, `/wishlist_remove`, `/stats`, `/pause`, and `/resume`. New users receive configured defaults; users can change region/currency to one of the synchronized pairs and set an IANA timezone. Deal and promotion listings use database records only. `/search` searches the local catalogue, and ambiguous wishlist titles are rejected rather than guessed. Free-to-keep and Free Weekend access are separate; unverified candidates are labeled, and only eligible promotions are queued for automatic alerts.

See the implementation specification for the planned product behavior, provider policies, and deployment requirements.
