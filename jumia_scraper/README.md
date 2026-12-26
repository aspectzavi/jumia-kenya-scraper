# Jumia Kenya Scraper

A complete product scraper for Jumia Kenya (jumia.co.ke) with deduplication, price tracking, Telegram/Email/SMS alerts, scheduling, and a web dashboard.

## Features

| Feature | Description |
|---------|-------------|
| 🛒 **Category scraping** | Scrape any category or all categories from Jumia Kenya |
| 📄 **Pagination control** | Scrape N pages or all pages automatically |
| 💾 **Deduplication** | SKU-based upsert — products are never duplicated |
| 🕒 **Freshness TTL** | Skip already-scraped data within a configurable time window |
| 🔍 **Content-hash detection** | Skip re-upserts when product data hasn't changed |
| 📊 **Price history** | Track price changes over time with all-time low detection |
| 📈 **Price trend charts** | SVG charts on every product page |
| 📱 **Telegram bot** | `/start`, `/stop`, `/status`, `/threshold`, `/search`, `/subscribe`, `/unsubscribe`, `/my_subs`, `/digest` |
| 🎯 **Watchlist** | Track specific SKUs with target price and min drop % alerts |
| ✉️ **Email alerts** | SMTP email notifications |
| 📱 **SMS alerts** | Africa's Talking or Twilio SMS notifications |
| ⏰ **Scheduling** | Hourly/daily automated scrapes with auto-alerts |
| 📊 **Dashboard** | Flask web UI at http://127.0.0.1:5000 |
| ⚡ **Live progress** | Real-time scrape progress tracking |
| 📤 **Export** | JSON and CSV export (all or bulk-selected products) |

## Quick start

```bash
cd jumia_scraper
pip install -r requirements.txt
python -m jumia_scraper.cli --init-db
python -m jumia_scraper.cli --category smartphones --pages 2
```

## Environment variables

Create a `.env` file in the project root (it is gitignored):

```ini
# Required for Telegram bot
TELEGRAM_BOT_TOKEN=your-bot-token-from-BotFather
JUMIA_AFFILIATE_TAG=your-affiliate-tag          # optional, for affiliate links

# Email (SMTP) alerts
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=your-email@gmail.com
SMTP_PASS=your-app-password
SMTP_FROM=alerts@yourdomain.com
SMTP_USE_TLS=true

# SMS alerts (Africa's Talking — recommended for Kenya)
AFRICASTALKING_USERNAME=your-username
AFRICASTALKING_API_KEY=your-api-key
AFRICASTALKING_SENDER_ID=JUMIAALERT

# SMS fallback (Twilio)
TWILIO_ACCOUNT_SID=your-sid
TWILIO_AUTH_TOKEN=your-token
TWILIO_FROM_NUMBER=+1234567890

# Flask dashboard secret
SECRET_KEY=change-this-in-production
```

## CLI usage

```bash
# Initialize the database
python -m jumia_scraper.cli --init-db

# Scrape a single category (1 page)
python -m jumia_scraper.cli --category smartphones --pages 1

# Scrape all pages of a category
python -m jumia_scraper.cli --category smartphones --all-pages

# Scrape all categories
python -m jumia_scraper.cli --all --pages 1

# Re-scrape even if data is fresh
python -m jumia_scraper.cli --category smartphones --pages 1 --force

# Resume an interrupted run
python -m jumia_scraper.cli --category smartphones --resume

# Export to JSON or CSV
python -m jumia_scraper.cli --category smartphones --format json --export-file products.json
python -m jumia_scraper.cli --category smartphones --format csv --export-file products.csv

# Send price-drop alerts manually
python -m jumia_scraper.cli --send-alerts

# Run the Telegram bot
python -m jumia_scraper.cli --telegram-bot

# Run on a schedule (hourly/daily)
python -m jumia_scraper.cli --all --pages 1 --schedule daily
```

### Watchlist commands

```bash
# Add a product to watch
python -m jumia_scraper.cli --watchlist-add 328773018 \
  --watchlist-contact-type telegram \
  --watchlist-contact-value 7839965688 \
  --watch-target-price 70000 \
  --watch-min-drop 10

# List watchlist items
python -m jumia_scraper.cli --watchlist-list

# Remove a watchlist item
python -m jumia_scraper.cli --watchlist-remove 328773018
```

## Telegram bot

Create a bot via [@BotFather](https://t.me/BotFather), then:

```bash
export TELEGRAM_BOT_TOKEN="your-bot-token"
python -m jumia_scraper.cli --telegram-bot
```

Users interact with your bot via these commands:

| Command | Description |
|---------|-------------|
| `/start` | Subscribe to price-drop alerts |
| `/stop` | Unsubscribe from all alerts |
| `/status` | Show your subscription settings |
| `/threshold <pct>` | Set minimum drop % (default 10) |
| `/search <query>` | Search Jumia for products |
| `/subscribe <SKU>` | Subscribe to a specific product |
| `/unsubscribe <SKU>` | Unsubscribe from a product |
| `/my_subs` | List your product subscriptions |
| `/digest` | Toggle daily digest mode |
| `/help` | Show this message |

## Web dashboard

Start the dashboard:

```bash
python -m jumia_scraper.dashboard
```

Then open http://127.0.0.1:5000

### Dashboard pages

| Page | URL | Description |
|------|-----|-------------|
| Overview | `/` | Stats, quick scrape form, recent runs, scheduled scrapes |
| Category listing | `/categories/<slug>` | Products in a category with search, filter, sort, pagination |
| Product detail | `/products/<sku>` | Full product info, price trend chart, specs, images |
| Price drops | `/price-drops` | Products where current price < old price |
| Price history | `/price-history` | All products with price history, all-time low flags |
| Product price history | `/price-history/<sku>` | Detailed price chart and table |
| Scrape runs | `/runs` | History of all scrape runs |
| Schedules | `/schedule` | Configure hourly/daily recurring scrapes |
| Subscribers | `/subscribers` | Telegram subscribers and alert management |
| Watchlist | `/watchlist` | Track specific SKUs with target prices |
| Live progress | `/progress` | Real-time scrape progress |
| Export | `/export/json` or `/export/csv` | Download all data |

## Project structure

```
jumia_scraper/
├── __init__.py
├── cli.py              # CLI entry point
├── config.py           # Configuration & environment variables
├── db.py               # SQLAlchemy models & database helpers
├── export.py           # JSON/CSV exporters
├── logging_config.py   # Logging setup
├── notifications.py    # Telegram/Email/SMS notification channels
├── pipeline.py         # Scraping orchestrator
├── scheduler.py        # Background scheduler for recurring scrapes
├── telegram_bot.py     # Telegram bot with inline keyboards
├── requirements.txt    # Python dependencies
├── scraper/
│   ├── __init__.py
│   ├── client.py       # HTTP client with rate limiting & retries
│   ├── category.py     # Category page walker with pagination
│   └── parsers.py      # HTML parsers for listing & detail pages
├── templates/          # Flask HTML templates
└── tests/              # Unit tests
```

## Database models

- **categories** — Jumia category slugs and metadata
- **products** — Product details (title, price, rating, images, etc.)
- **product_images** — Multiple images per product
- **product_specs** — Key-value specification pairs
- **price_history** — Historical price observations per SKU
- **scrape_runs** — Audit trail of scrape runs
- **scraped_urls** — URL fetch audit with freshness tracking
- **telegram_subscribers** — Telegram bot subscribers
- **product_subscriptions** — Per-product watchlist subscriptions
- **watchlist** — Deprecated: use product_subscriptions instead
- **notification_preferences** — Per-contact notification settings

## How deduplication works

1. **URL-level**: Each fetched URL is recorded in `scraped_urls` with a timestamp. URLs scraped within the freshness TTL (default 24 hours) are skipped.
2. **SKU-level**: Products use SKU as the primary key. Re-scraping performs an `UPSERT` — updating only changed fields.
3. **Content-hash**: A hash of title + price + rating + review count is computed. If unchanged, the product is skipped entirely (no database write).
4. **Price history**: Every price observation is recorded, enabling genuine price-drop detection (current price < historical minimum) rather than trusting Jumia's displayed "old price".

## Alerts

Alerts fire when:

- **Price drops**: Current price is lower than the historical minimum for that SKU
- **Watchlist targets**: Current price ≤ your target price, or drop ≥ your min_drop_pct

Alerts are sent via:
- Telegram (bot messages)
- Email (SMTP)
- SMS (Africa's Talking / Twilio)

## Testing

```bash
pip install pytest
pytest jumia_scraper/tests/
```

## License

MIT
