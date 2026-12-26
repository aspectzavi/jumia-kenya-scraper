"""Configuration for the Jumia Kenya scraper."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# Load .env file if present (for secrets like TELEGRAM_BOT_TOKEN)
try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    load_dotenv(Path(__file__).resolve().parent / ".env")
except ImportError:
    pass

# Contact email goes in the User-Agent (robots.txt requirement).
CONTACT_EMAIL = os.getenv("JUMIA_CONTACT_EMAIL", "scraper@example.com")
USER_AGENT = f"JumiaKEScraper/1.0 (+mailto:{CONTACT_EMAIL})"

# Telegram Bot token
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")

# Flask secret key for session signing
SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-change-me")

# Affiliate tag for tracking links
AFFILIATE_TAG = os.getenv("JUMIA_AFFILIATE_TAG", "")

BASE_URL = "https://www.jumia.co.ke"
REQUESTS_PER_SECOND = 1.0  # well under 200 RPM
MAX_RETRIES = 3
REQUEST_TIMEOUT = 30.0

# SQLite by default; override with DATABASE_URL env var for PostgreSQL.
# Example: DATABASE_URL=postgresql+psycopg2://user:pass@localhost:5432/jumia
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///jumia.db")

# Pool settings for PostgreSQL (ignored for SQLite).
DB_POOL_SIZE = int(os.getenv("DB_POOL_SIZE", "5"))
DB_MAX_OVERFLOW = int(os.getenv("DB_MAX_OVERFLOW", "10"))
DB_POOL_TIMEOUT = int(os.getenv("DB_POOL_TIMEOUT", "30"))

# TTL for "fresh" data before re-scraping.
DEFAULT_MAX_AGE_HOURS = 24

# Top-level category slugs (curated). Use --discover to pull from sitemap.
CATEGORIES: list[str] = [
    "smartphones",
    "mobile-phones",
    "tablets",
    "laptops",
    "televisions",
    "refrigerators",
    "washing-machines",
    "air-conditioners",
    "groceries",
    "fashion",
    "shoes",
    "watches",
    "beauty",
    "baby-products",
    "toys-games",
    "home-office",
    "furniture",
    "kitchen-dining",
    "sports-fitness",
    "automotive",
    "health",
    "books",
]

# Raw HTML snapshot directory (optional).
SNAPSHOT_DIR = Path(os.getenv("JUMIA_SNAPSHOT_DIR", "snapshots"))

# Concurrency settings for parallel category scraping.
MAX_CONCURRENT_CATEGORIES = int(os.getenv("MAX_CONCURRENT_CATEGORIES", "4"))
MAX_CONCURRENT_DETAILS = int(os.getenv("MAX_CONCURRENT_DETAILS", "8"))

# Email (SMTP) configuration
SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASS = os.getenv("SMTP_PASS", "")
SMTP_FROM = os.getenv("SMTP_FROM", "alerts@jumiascraper.local")
SMTP_USE_TLS = os.getenv("SMTP_USE_TLS", "true").lower() == "true"

# SMS (Africa's Talking) configuration
AFRICASTALKING_USERNAME = os.getenv("AFRICASTALKING_USERNAME", "")
AFRICASTALKING_API_KEY = os.getenv("AFRICASTALKING_API_KEY", "")
AFRICASTALKING_SENDER_ID = os.getenv("AFRICASTALKING_SENDER_ID", "JUMIAALERT")

# SMS (Twilio) fallback configuration
TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "")
TWILIO_FROM_NUMBER = os.getenv("TWILIO_FROM_NUMBER", "")

@dataclass
class ScrapeSettings:
    categories: list[str] = field(default_factory=lambda: list(CATEGORIES))
    pages: int | None = None          # None means --all-pages
    all_pages: bool = False
    detail: bool = False
    force: bool = False
    max_age_hours: int = DEFAULT_MAX_AGE_HOURS
    concurrency: int = 1
    dry_run: bool = False
    discover: bool = False
    resume: bool = False
    export_format: str | None = None   # 'json' | 'csv' | None
    export_file: str | None = None     # path to write export
    schedule: str | None = None        # 'hourly' | 'daily' | None
