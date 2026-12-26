"""CLI entry point for the Jumia Kenya scraper."""
from __future__ import annotations

import argparse
import sys

from .config import ScrapeSettings, CATEGORIES
from .logging_config import setup_logging


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="jumia-scraper", description="Scrape Jumia Kenya")
    p.add_argument("--category", "-c", help="Single category slug, e.g. smartphones")
    p.add_argument("--all", action="store_true", help="Scrape all configured categories")
    p.add_argument("--pages", type=int, default=None, help="Number of pages per category")
    p.add_argument("--all-pages", action="store_true", help="Scrape all pages")
    p.add_argument("--detail", action="store_true", help="Enrich with product detail pages")
    p.add_argument("--force", action="store_true", help="Re-scrape even if fresh")
    p.add_argument("--max-age", type=int, default=24, help="Freshness TTL in hours")
    p.add_argument("--concurrency", type=int, default=1, help="Concurrent workers")
    p.add_argument("--dry-run", action="store_true", help="Parse only, no DB writes")
    p.add_argument("--discover", action="store_true", help="Discover categories from sitemap")
    p.add_argument("--resume", action="store_true", help="Resume interrupted runs")
    p.add_argument("--format", choices=["json", "csv"], default=None, help="Export format")
    p.add_argument("--export-file", default=None, help="Path to write exported data")
    p.add_argument("--schedule", choices=["hourly", "daily"], default=None, help="Run on a schedule")
    p.add_argument("--telegram-bot", action="store_true", help="Run Telegram bot in polling mode")
    p.add_argument("--send-alerts", action="store_true", help="Send price-drop alerts after scrape")
    p.add_argument("--watchlist-add", metavar="SKU", help="Add SKU to watchlist")
    p.add_argument("--watchlist-remove", metavar="SKU", help="Remove SKU from watchlist")
    p.add_argument("--watchlist-list", action="store_true", help="List watchlist items")
    p.add_argument("--watchlist-contact-type", choices=["telegram", "email", "sms"], default="telegram", help="Contact type for watchlist")
    p.add_argument("--watchlist-contact-value", metavar="VALUE", help="Contact value (chat_id/email/phone)")
    p.add_argument("--watch-target-price", type=int, metavar="PRICE", help="Target price for watchlist alert")
    p.add_argument("--watch-min-drop", type=int, metavar="PCT", help="Minimum drop %% for watchlist alert")
    p.add_argument("--init-db", action="store_true", help="Create database tables and exit")
    return p


def to_settings(args: argparse.Namespace) -> ScrapeSettings:
    cats: list[str] = []
    if args.all:
        cats = list(CATEGORIES)
    elif args.category:
        cats = [args.category]
    elif args.discover:
        cats = []  # filled in later by discovery step
    else:
        print("Specify --category, --all, or --discover", file=sys.stderr)
        sys.exit(2)
    return ScrapeSettings(
        categories=cats,
        pages=args.pages,
        all_pages=args.all_pages,
        detail=args.detail,
        force=args.force,
        max_age_hours=args.max_age,
        concurrency=args.concurrency,
        dry_run=args.dry_run,
        discover=args.discover,
        resume=args.resume,
        export_format=args.format,
        export_file=args.export_file,
        schedule=args.schedule,
    )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.init_db:
        from .db import init_db
        init_db()
        print("Database initialized.")
        return 0

    setup_logging()

    # Watchlist management commands
    if args.watchlist_list or args.watchlist_add or args.watchlist_remove:
        from .db import get_session, Watchlist, Product
        session = get_session()
        try:
            if args.watchlist_list:
                items = session.query(Watchlist).filter_by(active=True).all()
                print(f"{'SKU':<20} {'Contact':<25} {'Target':<10} {'MinDrop':<8} {'Active':<8}")
                print("-" * 75)
                for w in items:
                    p = session.get(Product, w.sku)
                    title = p.title[:40] if p else w.sku
                    print(f"{w.sku:<20} {w.contact_value:<25} {str(w.target_price):<10} {str(w.min_drop_pct):<8} {str(w.active):<8}")
                return 0

            if args.watchlist_add:
                contact_type = args.watchlist_contact_type
                contact_value = args.watchlist_contact_value or ""
                if not contact_value:
                    print("Error: --watchlist-contact-value required with --watchlist-add", file=sys.stderr)
                    return 2
                w = Watchlist(
                    sku=args.watchlist_add,
                    contact_type=contact_type,
                    contact_value=contact_value,
                    target_price=args.watch_target_price,
                    min_drop_pct=args.watch_min_drop,
                    active=True,
                )
                session.add(w)
                session.commit()
                print(f"Added {args.watchlist_add} to watchlist ({contact_type}:{contact_value})")
                return 0

            if args.watchlist_remove:
                w = session.query(Watchlist).filter_by(sku=args.watchlist_remove, active=True).first()
                if w:
                    w.active = False
                    session.commit()
                    print(f"Removed {args.watchlist_remove} from watchlist")
                else:
                    print(f"Not found: {args.watchlist_remove}")
                return 0
        finally:
            session.close()

    if args.telegram_bot:
        from .telegram_bot import run_bot_polling
        run_bot_polling()
        return 0

    settings = to_settings(args)
    print("Scrape settings:", settings)

    from .pipeline import run
    totals = run(settings, progress=print, resume=args.resume)
    print("Totals:", totals)

    if args.send_alerts:
        from .telegram_bot import send_price_drop_alerts
        sent = send_price_drop_alerts()
        print(f"Sent {sent} price-drop/watchlist alerts")

    if settings.export_format:
        from .export import export_products
        path = settings.export_file or f"jumia_export.{settings.export_format}"
        exported = export_products(settings.export_format, path, settings.categories)
        print(f"Exported {exported} rows to {path}")

    if settings.schedule:
        from .scheduler import run_scheduled
        run_scheduled(settings, schedule=settings.schedule)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
