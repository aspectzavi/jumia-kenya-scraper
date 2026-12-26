# Jumia Kenya Scraper

Scrape product listings from jumia.co.ke into a SQLite/PostgreSQL database, with deduplication so already-scraped data is skipped.

## Quick start

```bash
cd jumia_scraper
pip install -r requirements.txt
python -m cli --init-db
python -m cli --category smartphones --pages 2
```

## CLI

- `--category SLUG` single category
- `--all` all configured categories
- `--pages N` / `--all-pages`
- `--detail` enrich with product detail pages
- `--force` re-scrape even if fresh
- `--max-age HOURS` freshness TTL (default 24)
- `--dry-run` parse only, no DB writes
- `--discover` discover categories from sitemap
- `--init-db` create tables

## Telegram Price-Drop Bot

Set env vars:
```
export TELEGRAM_BOT_TOKEN="your-bot-token"
export JUMIA_AFFILIATE_TAG="your-affiliate-tag"  # optional
```

Run the bot in polling mode:
```
python -m jumia_scraper.cli --telegram-bot
```

Send price-drop alerts manually:
```
python -m jumia_scraper.cli --send-alerts
```

Or trigger from the dashboard: Subscribers → "Send price-drop alerts now".

## Phase status
All phases complete. Dashboard at http://127.0.0.1:5000