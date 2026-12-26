"""Pipeline orchestrator for the Jumia Kenya scraper."""
from __future__ import annotations

import hashlib
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Callable

from .config import BOT_TOKEN, ScrapeSettings
from .db import (
    init_db,
    get_session,
    upsert_product,
    record_scraped_url,
    record_price_history,
    is_url_fresh,
    get_or_create_category,
    Product,
    ScrapeRun,
)
from .notifications import NotificationManager, send_price_drop_alerts
from .scraper.client import HttpClient
from .scraper.category import iter_category_pages, discover_categories
from .scraper.parsers import parse_detail


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _hash(data: dict) -> str:
    key = f"{data.get('title')}|{data.get('price_kes')}|{data.get('rating')}|{data.get('review_count')}"
    return hashlib.sha256(key.encode()).hexdigest()


def _latest_run(session, category: str):
    return (
        session.query(ScrapeRun)
        .filter(ScrapeRun.category == category)
        .order_by(ScrapeRun.started_at.desc())
        .first()
    )


logger = logging.getLogger("jumia_scraper")

# In-memory progress store for live dashboard polling
# Key: category slug -> dict with current job state
active_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()


def _set_progress(slug: str, **kwargs):
    with _jobs_lock:
        if slug not in active_jobs:
            active_jobs[slug] = {
                "status": "running",
                "page": 0,
                "total_pages": None,
                "products_found": 0,
                "new": 0,
                "updated": 0,
                "skipped": 0,
                "noop": 0,
                "errors": 0,
                "current_product": "",
                "started_at": _now().isoformat(),
                "finished_at": None,
            }
        active_jobs[slug].update(kwargs)


def _clear_progress(slug: str):
    with _jobs_lock:
        if slug in active_jobs:
            active_jobs[slug]["status"] = "done"
            active_jobs[slug]["finished_at"] = _now().isoformat()


def _scrape_category(
    slug: str,
    settings: ScrapeSettings,
    resume: bool = False,
) -> dict:
    """Scrape a single category in its own thread with its own DB session and client.

    Returns a dict with totals for this category.
    """
    log = logger.info
    session = get_session()
    client = HttpClient()
    totals = {"new": 0, "updated": 0, "skipped": 0, "noop": 0, "pages": 0, "errors": 0}

    try:
        _set_progress(
            slug,
            status="running",
            page=0,
            products_found=0,
            new=0,
            updated=0,
            skipped=0,
            noop=0,
            errors=0,
            current_product="",
            finished_at=None,
        )
        log(f"Category: {slug}")

        # Resume support
        start_page = 1
        run_row = None
        if resume:
            prev = _latest_run(session, slug)
            if prev and prev.status in ("running", "failed") and (prev.pages_scraped or 0) > 0:
                start_page = (prev.pages_scraped or 0) + 1
                run_row = prev
                log(f"  resuming from page {start_page} (run #{prev.id})")

        cat = get_or_create_category(session, slug)
        session.commit()

        if run_row is None:
            run_row = ScrapeRun(category=slug, status="running")
            session.add(run_row)
            session.commit()

        try:
            for page, products in iter_category_pages(
                client,
                slug,
                max_pages=settings.pages,
                all_pages=settings.all_pages,
                start_page=start_page,
            ):
                totals["pages"] += 1
                run_row.pages_scraped = (run_row.pages_scraped or 0) + 1
                session.commit()
                log(f"  page {page}: {len(products)} products")
                _set_progress(
                    slug,
                    page=page,
                    total_pages=settings.pages if settings.pages else None,
                    products_found=totals["new"] + totals["updated"] + totals["skipped"] + totals["noop"],
                )
                for p in products:
                    url = p["url"]
                    if not settings.force and is_url_fresh(session, url, settings.max_age_hours):
                        totals["skipped"] += 1
                        continue
                    try:
                        p["category_id"] = cat.id
                        new_hash = _hash(p)
                        # content-hash no-op check
                        existing = session.get(Product, p["sku"])
                        if existing is not None and existing.content_hash == new_hash and not settings.force:
                            record_scraped_url(session, url, "ok", 200)
                            totals["noop"] += 1
                            session.commit()
                            continue

                        p["content_hash"] = new_hash
                        if settings.detail:
                            try:
                                resp_detail = client.get(url)
                                d = parse_detail(resp_detail.text)
                                if d.get("brand"):
                                    p["brand"] = d["brand"]
                                if d.get("description"):
                                    p["description"] = d["description"]
                                p["_specs"] = d.get("specs", [])
                                p["_images"] = d.get("images", [])
                                p["seller_name"] = d.get("seller_name")
                                p["stock_status"] = d.get("stock_status")
                                p["shipping_info"] = d.get("shipping_info")
                                p["return_policy"] = d.get("return_policy")
                                p["warranty"] = d.get("warranty")
                            except Exception as e:
                                log(f"    detail error {url}: {e}")
                                totals["errors"] += 1
                        if settings.dry_run:
                            log(f"    dry-run: {p['sku']} {p['title'][:40]}")
                            continue
                        prod, created = upsert_product(session, p)
                        # record price history for genuine drop detection
                        if p.get("price_kes"):
                            record_price_history(session, p["sku"], p["price_kes"])
                        # persist specs & images
                        from .db import ProductSpec, ProductImage
                        session.query(ProductSpec).filter_by(product_sku=prod.sku).delete()
                        session.query(ProductImage).filter_by(product_sku=prod.sku).delete()
                        for i, (k, v) in enumerate(p.get("_specs", [])):
                            session.add(ProductSpec(product_sku=prod.sku, key=k, value=v))
                        for i, img in enumerate(p.get("_images", [])):
                            session.add(ProductImage(product_sku=prod.sku, url=img, position=i))
                        record_scraped_url(session, url, "ok", 200)
                        if created:
                            totals["new"] += 1
                        else:
                            totals["updated"] += 1
                        session.commit()
                    except Exception as e:
                        session.rollback()
                        log(f"    error {p.get('sku')}: {e}")
                        totals["errors"] += 1
                _set_progress(
                    slug,
                    page=page,
                    products_found=totals["new"] + totals["updated"] + totals["skipped"] + totals["noop"],
                    new=totals["new"],
                    updated=totals["updated"],
                    skipped=totals["skipped"],
                    noop=totals["noop"],
                    errors=totals["errors"],
                    current_product=products[-1]["title"][:60] if products else "",
                )
            run_row.status = "done"
            run_row.finished_at = _now()
            run_row.products_new = totals["new"]
            run_row.products_updated = totals["updated"]
            cat.last_scraped_at = _now()
            session.commit()
            _clear_progress(slug)
        except Exception as e:
            run_row.status = "failed"
            run_row.error = str(e)
            run_row.finished_at = _now()
            session.commit()
            with _jobs_lock:
                if slug in active_jobs:
                    active_jobs[slug]["status"] = "failed"
                    active_jobs[slug]["error"] = str(e)
                    active_jobs[slug]["finished_at"] = _now().isoformat()
    finally:
        client.close()
        session.close()

    return totals


def run(
    settings: ScrapeSettings,
    progress: Callable[[str], None] | None = None,
    resume: bool = False,
    stop_event: threading.Event | None = None,
) -> dict:
    log = progress or logger.info
    init_db()

    categories = settings.categories
    if settings.discover and not categories:
        # Discovery needs its own client/session
        client = HttpClient()
        session = get_session()
        try:
            categories = discover_categories(client)
            log(f"Discovered {len(categories)} categories")
        finally:
            client.close()
            session.close()

    totals = {"new": 0, "updated": 0, "skipped": 0, "noop": 0, "pages": 0, "errors": 0}

    # Use ThreadPoolExecutor for concurrent category scraping
    max_workers = min(settings.concurrency, len(categories)) if settings.concurrency > 0 else len(categories)
    log(f"Starting scrape of {len(categories)} categories with {max_workers} concurrent workers")

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(_scrape_category, slug, settings, resume): slug
            for slug in categories
        }

        for future in as_completed(futures):
            slug = futures[future]
            try:
                cat_totals = future.result()
                totals["new"] += cat_totals["new"]
                totals["updated"] += cat_totals["updated"]
                totals["skipped"] += cat_totals["skipped"]
                totals["noop"] += cat_totals["noop"]
                totals["pages"] += cat_totals["pages"]
                totals["errors"] += cat_totals["errors"]
                log(f"Category {slug} complete: {cat_totals}")
            except Exception as exc:
                log(f"Category {slug} failed: {exc}")
                totals["errors"] += 1

            # Check if stop was requested
            if stop_event and stop_event.is_set():
                log("Stop requested, stopping remaining categories")
                # Cancel remaining futures
                for f in futures:
                    f.cancel()
                break

    # Send multi-channel price-drop alerts after all categories complete
    try:
        from .config import BOT_TOKEN
        notifier = NotificationManager(BOT_TOKEN)
        sent = send_price_drop_alerts(notifier)
        if sent:
            log(f"Sent {sent} price-drop/watchlist alerts")
    except Exception as exc:  # noqa: BLE001
        logger.warning("Alert notification failed: %s", exc)

    log(f"Done: {totals}")
    return totals
