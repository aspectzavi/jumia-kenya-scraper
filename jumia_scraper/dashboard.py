"""Flask dashboard for the Jumia Kenya scraper database."""
from __future__ import annotations

import threading
import tempfile
import os

from flask import Flask, render_template, request, redirect, url_for, send_file, flash, jsonify

from .db import get_session, Category, Product, ProductSpec, ProductImage, ScrapeRun, ScrapeSchedule, TelegramSubscriber, PriceHistory, Watchlist, _now
from .export import export_products
from .pipeline import run, active_jobs
from .config import ScrapeSettings, SECRET_KEY
from .scheduler import ScheduleManager

app = Flask(__name__)
app.secret_key = SECRET_KEY

scheduler_mgr = ScheduleManager(get_session, run)


# ---------------------------------------------------------------------------
# Background scrape manager
# ---------------------------------------------------------------------------
class ScrapeJob:
    def __init__(self, slug: str, pages: int | None, detail: bool, force: bool = False,
                 max_age: int = 24, concurrency: int = 1, all_pages: bool = False):
        self.slug = slug
        self.pages = pages
        self.detail = detail
        self.force = force
        self.max_age = max_age
        self.concurrency = concurrency
        self.all_pages = all_pages
        self.status = "queued"  # queued | running | done | failed
        self.totals = {}
        self.error = ""
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        self.status = "running"
        try:
            settings = ScrapeSettings(
                categories=[self.slug],
                pages=None if self.all_pages else self.pages,
                all_pages=self.all_pages,
                detail=self.detail,
                force=self.force,
                max_age_hours=self.max_age,
                concurrency=self.concurrency,
            )
            self.totals = run(settings, progress=lambda m: None, resume=False, stop_event=self.stop_event)
            self.status = "done"
        except Exception as exc:  # noqa: BLE001
            self.status = "failed"
            self.error = str(exc)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_event.set()


_jobs: dict[str, ScrapeJob] = {}
_jobs_lock = threading.Lock()


def _session():
    return get_session()


@app.route("/")
def index():
    session = _session()
    try:
        cats = session.query(Category).order_by(Category.slug).all()
        counts = {c.id: session.query(Product).filter_by(category_id=c.id).count() for c in cats}
        runs = session.query(ScrapeRun).order_by(ScrapeRun.started_at.desc()).limit(10).all()
        total_products = session.query(Product).count()
        # Scheduler status
        scheds = session.query(ScrapeSchedule).order_by(ScrapeSchedule.category).all()
        sched_info = []
        for s in scheds:
            sched_info.append({
                "category": s.category,
                "enabled": s.enabled,
                "interval": s.interval,
                "pages": s.pages,
                "detail": s.detail,
                "next_run_at": s.next_run_at,
                "last_run_at": s.last_run_at,
            })
        return render_template(
            "index.html",
            cats=cats,
            counts=counts,
            runs=runs,
            total_products=total_products,
            scheds=sched_info,
        )
    finally:
        session.close()


@app.route("/categories/<slug>")
def category_detail(slug):
    session = _session()
    try:
        cat = session.query(Category).filter_by(slug=slug).one_or_none()
        if cat is None:
            return "Category not found", 404

        q = request.args.get("q", "").strip()
        min_price = request.args.get("min_price", type=int)
        max_price = request.args.get("max_price", type=int)
        sort = request.args.get("sort", "price_asc")
        page = request.args.get("page", 1, type=int)
        per_page = 20

        pq = session.query(Product).filter_by(category_id=cat.id)
        if q:
            like = f"%{q}%"
            pq = pq.filter(Product.title.ilike(like))
        if min_price is not None:
            pq = pq.filter(Product.price_kes >= min_price)
        if max_price is not None:
            pq = pq.filter(Product.price_kes <= max_price)

        if sort == "price_desc":
            pq = pq.order_by(Product.price_kes.desc())
        elif sort == "name":
            pq = pq.order_by(Product.title.asc())
        else:
            pq = pq.order_by(Product.price_kes.asc())

        total = pq.count()
        products = pq.offset((page - 1) * per_page).limit(per_page).all()
        pages = (total + per_page - 1) // per_page

        # active job for this category, if any
        with _jobs_lock:
            active_job = _jobs.get(slug)

        return render_template(
            "category.html",
            cat=cat,
            products=products,
            q=q,
            min_price=min_price,
            max_price=max_price,
            sort=sort,
            page=page,
            pages=pages,
            total=total,
            active_job=active_job,
        )
    finally:
        session.close()


@app.route("/products/<sku>")
def product_detail(sku):
    session = _session()
    try:
        p = session.get(Product, sku)
        if p is None:
            return "Product not found", 404
        cat = session.get(Category, p.category_id) if p.category_id else None
        specs = session.query(ProductSpec).filter_by(product_sku=sku).all()
        images = session.query(ProductImage).filter_by(product_sku=sku).order_by(ProductImage.position).all()

        # Build price trend chart data
        history = sorted(p.price_history, key=lambda h: h.observed_at) if p.price_history else []
        for h in history:
            h.date_str = h.observed_at.strftime("%Y-%m-%d") if hasattr(h.observed_at, "strftime") else str(h.observed_at)[:10]
        chart_points = ""
        chart_min = chart_max = 0
        is_all_time_low = False
        if len(history) > 1:
            prices = [h.price_kes for h in history]
            chart_min = min(prices)
            chart_max = max(prices)
            price_range = (chart_max - chart_min) or 1
            n = len(history)
            pts = []
            for i, h in enumerate(history):
                x = 50 + (i * 530 // (n - 1))
                y = 200 - ((h.price_kes - chart_min) * 170 // price_range)
                pts.append(f"{x},{y}")
            chart_points = " ".join(pts)
            is_all_time_low = p.price_kes == chart_min

        return render_template(
            "product.html",
            p=p,
            cat=cat,
            specs=specs,
            images=images,
            history=history,
            chart_points=chart_points,
            chart_min=chart_min,
            chart_max=chart_max,
            is_all_time_low=is_all_time_low,
        )
    finally:
        session.close()


@app.route("/runs")
def runs():
    session = _session()
    try:
        runs = session.query(ScrapeRun).order_by(ScrapeRun.started_at.desc()).all()
        return render_template("runs.html", runs=runs)
    finally:
        session.close()


@app.route("/price-drops")
def price_drops():
    """Products whose latest price is lower than a previous scrape's price."""
    session = _session()
    try:
        # Compare current price_kes against old_price_kes as a proxy for a drop,
        # plus list recently-updated products as price-change candidates.
        products = (
            session.query(Product)
            .filter(
                Product.old_price_kes.isnot(None),
                Product.price_kes.isnot(None),
                Product.price_kes < Product.old_price_kes,
            )
            .order_by(Product.updated_at.desc())
            .limit(100)
            .all()
        )
        # Compute real all-time low flag from price history
        for p in products:
            hist = [h.price_kes for h in p.price_history] if p.price_history else []
            p.is_all_time_low = bool(hist) and p.price_kes == min(hist)
        return render_template("price_drops.html", products=products)
    finally:
        session.close()


@app.route("/price-history")
def price_history_list():
    """List all products with price history and all-time low flags."""
    session = _session()
    try:
        # Only products that have at least one price history entry
        products = (
            session.query(Product)
            .join(PriceHistory, Product.sku == PriceHistory.sku)
            .distinct()
            .order_by(Product.updated_at.desc())
            .limit(200)
            .all()
        )
        for p in products:
            hist = [h.price_kes for h in p.price_history] if p.price_history else []
            p.all_time_low = bool(hist) and p.price_kes == min(hist)
            p.price_count = len(hist)
            p.min_price_ever = min(hist) if hist else None
        return render_template("price_history.html", products=products)
    finally:
        session.close()


@app.route("/price-history/<sku>")
def price_history_detail(sku):
    """Detailed price history for a single product."""
    session = _session()
    try:
        p = session.get(Product, sku)
        if p is None:
            return "Product not found", 404
        cat = session.get(Category, p.category_id) if p.category_id else None
        history = sorted(p.price_history, key=lambda h: h.observed_at) if p.price_history else []
        for h in history:
            h.date_str = h.observed_at.strftime("%Y-%m-%d %H:%M") if hasattr(h.observed_at, "strftime") else str(h.observed_at)[:16]

        # Build chart data
        chart_points = ""
        chart_min = chart_max = 0
        if len(history) > 1:
            prices = [h.price_kes for h in history]
            chart_min = min(prices)
            chart_max = max(prices)
            price_range = (chart_max - chart_min) or 1
            n = len(history)
            pts = []
            for i, h in enumerate(history):
                x = 50 + (i * 530 // (n - 1))
                y = 200 - ((h.price_kes - chart_min) * 170 // price_range)
                pts.append(f"{x},{y}")
            chart_points = " ".join(pts)

        hist_min = min([h.price_kes for h in history]) if history else None
        is_all_time_low = bool(hist_min) and p.price_kes == hist_min

        return render_template(
            "price_history_detail.html",
            p=p,
            cat=cat,
            history=history,
            chart_points=chart_points,
            chart_min=chart_min,
            chart_max=chart_max,
            is_all_time_low=is_all_time_low,
        )
    finally:
        session.close()


@app.route("/scrape", methods=["POST"])
def scrape():
    all_categories = request.form.get("all_categories") == "on"
    slug = request.form.get("slug", "smartphones")
    pages = request.form.get("pages", type=int)
    all_pages = request.form.get("all_pages") == "on"
    detail = request.form.get("detail") == "on"
    force = request.form.get("force") == "on"
    max_age = request.form.get("max_age", type=int) or 24
    concurrency = request.form.get("concurrency", type=int) or 1

    # Determine categories to scrape
    if all_categories:
        session = _session()
        try:
            cats = [c.slug for c in session.query(Category).order_by(Category.slug).all()]
        finally:
            session.close()
        if not cats:
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return jsonify({"status": "error", "message": "No categories found in database."}), 400
            flash("No categories found in database. Scrape at least one category first.")
            return redirect(url_for("index"))
    else:
        cats = [slug]

    # Start a background job for each category
    with _jobs_lock:
        for c in cats:
            existing = _jobs.get(c)
            if existing and existing.status in ("queued", "running"):
                continue  # skip, already running
            job = ScrapeJob(c, pages if not all_pages else None, detail, force, max_age, concurrency, all_pages)
            _jobs[c] = job
            job.start()

    if all_categories:
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return jsonify({
                "status": "started",
                "category": "all",
                "pages": len(cats),
                "detail": detail,
                "force": force,
                "max_age": max_age,
                "concurrency": concurrency,
            })
        flash(f"Scrape started for all {len(cats)} categories (all_pages={all_pages}, force={force}).")
        return redirect(url_for("index"))

    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({
            "status": "started",
            "category": slug,
            "pages": pages if not all_pages else "all",
            "detail": detail,
            "force": force,
            "max_age": max_age,
            "concurrency": concurrency,
        })
    flash(f"Scrape started for {slug} ({'all pages' if all_pages else pages} page(s), detail={detail}, force={force}).")
    return redirect(url_for("category_detail", slug=slug))


@app.route("/scrape/status/<slug>")
def scrape_status(slug):
    with _jobs_lock:
        job = _jobs.get(slug)
    if job is None:
        return jsonify({"status": "idle"})
    return jsonify({
        "status": job.status,
        "totals": job.totals,
        "error": job.error,
    })


@app.route("/scrape/status/all")
def scrape_status_all_view():
    with _jobs_lock:
        statuses = {c: {"status": j.status, "totals": j.totals, "error": j.error}
                    for c, j in _jobs.items()}
    return jsonify(statuses)


@app.route("/scrape/stop/<slug>", methods=["POST"])
def scrape_stop(slug):
    """Stop a running scrape for a specific category."""
    with _jobs_lock:
        job = _jobs.get(slug)
    if job is None:
        return jsonify({"status": "not_found", "message": f"No active scrape for {slug}"})
    job.stop()
    return jsonify({"status": "stopping", "category": slug})


@app.route("/scrape/stop/all", methods=["POST"])
def scrape_stop_all():
    """Stop all running scrapes."""
    with _jobs_lock:
        for slug, job in _jobs.items():
            if job.status in ("queued", "running"):
                job.stop()
    return jsonify({"status": "stopping_all", "count": len(_jobs)})


@app.route("/scrape/progress/<slug>")
def scrape_progress(slug):
    """Return live progress for a category scrape."""
    job = active_jobs.get(slug)
    if job is None:
        return jsonify({"status": "idle"})
    return jsonify(job)


@app.route("/scrape/progress/all")
def scrape_progress_all():
    """Return live progress for all active scrapes."""
    return jsonify(active_jobs)


@app.route("/resume", methods=["POST"])
def resume():
    """Resume the most recent interrupted/failed run per category."""
    session = _session()
    try:
        from sqlalchemy import func
        # latest run per category
        subq = (
            session.query(ScrapeRun.category, func.max(ScrapeRun.started_at).label("max_started"))
            .group_by(ScrapeRun.category)
            .subquery()
        )
        runs = (
            session.query(ScrapeRun)
            .join(subq, (ScrapeRun.category == subq.c.category) & (ScrapeRun.started_at == subq.c.max_started))
            .all()
        )
    finally:
        session.close()

    resumed = 0
    for r in runs:
        if r.status in ("running", "failed") and r.pages_scraped and r.pages_scraped > 0:
            slug = r.category
            with _jobs_lock:
                existing = _jobs.get(slug)
                if existing and existing.status in ("queued", "running"):
                    continue
                job = ScrapeJob(slug, None, False, False, 24, 1, True)
                _jobs[slug] = job
                job.start()
            resumed += 1

    flash(f"Resumed {resumed} interrupted run(s).")
    return redirect(url_for("index"))


@app.route("/init-db", methods=["POST"])
def init_db_route():
    from .db import init_db
    init_db()
    flash("Database tables initialized.")
    return redirect(url_for("index"))


@app.route("/discover", methods=["POST"])
def discover():
    """Discover categories from the Jumia homepage and add them to the DB."""
    from .scraper.category import discover_categories
    from .scraper.client import HttpClient
    from .db import get_or_create_category

    client = HttpClient()
    try:
        slugs = discover_categories(client)
    finally:
        client.close()

    session = _session()
    try:
        added = 0
        for slug in slugs:
            cat = session.query(Category).filter_by(slug=slug).one_or_none()
            if cat is None:
                get_or_create_category(session, slug)
                added += 1
        session.commit()
    finally:
        session.close()

    flash(f"Discovered {len(slugs)} categories, {added} new added to DB.")
    return redirect(url_for("index"))


@app.route("/schedule")
def schedule_list():
    session = _session()
    try:
        scheds = session.query(ScrapeSchedule).order_by(ScrapeSchedule.category).all()
        return render_template("schedule.html", scheds=scheds)
    finally:
        session.close()


@app.route("/schedule/<category>/toggle", methods=["POST"])
def schedule_toggle(category):
    session = _session()
    try:
        s = session.query(ScrapeSchedule).filter_by(category=category).one_or_none()
        if s is None:
            s = ScrapeSchedule(
                category=category,
                enabled=True,
                interval="daily",
                pages=1,
                detail=False,
                next_run_at=_now(),
            )
            session.add(s)
        else:
            s.enabled = not s.enabled
            if s.enabled:
                s.next_run_at = _now()
        session.commit()
        enabled = s.enabled
        interval = s.interval
        pages = s.pages
        detail = s.detail
    finally:
        session.close()

    if enabled:
        scheduler_mgr.enable(category, interval=interval, pages=pages, detail=detail)
        flash(f"Schedule enabled for {category} ({interval}).")
    else:
        scheduler_mgr.disable(category)
        flash(f"Schedule disabled for {category}.")
    return redirect(url_for("schedule_list"))


@app.route("/schedule/<category>/configure", methods=["POST"])
def schedule_configure(category):
    interval = request.form.get("interval", "daily")
    pages = request.form.get("pages", type=int) or 1
    detail = request.form.get("detail") == "on"

    session = _session()
    try:
        s = session.query(ScrapeSchedule).filter_by(category=category).one_or_none()
        if s is None:
            s = ScrapeSchedule(
                category=category,
                enabled=True,
                interval=interval,
                pages=pages,
                detail=detail,
                next_run_at=_now(),
            )
            session.add(s)
        else:
            s.interval = interval
            s.pages = pages
            s.detail = detail
            s.enabled = True
            s.next_run_at = _now()
        session.commit()
    finally:
        session.close()

    scheduler_mgr.enable(category, interval=interval, pages=pages, detail=detail)
    flash(f"Schedule configured for {category} ({interval}, {pages} page(s), detail={detail}).")
    return redirect(url_for("schedule_list"))


@app.route("/watchlist")
def watchlist():
    """List watchlist items."""
    session = _session()
    try:
        items = session.query(Watchlist).order_by(Watchlist.created_at.desc()).all()
        # Enrich with product data
        for w in items:
            w.product_obj = session.get(Product, w.sku)
        return render_template("watchlist.html", items=items)
    finally:
        session.close()


@app.route("/watchlist/add", methods=["POST"])
def watchlist_add():
    """Add a SKU to the watchlist."""
    sku = request.form.get("sku")
    contact_type = request.form.get("contact_type", "telegram")
    contact_value = request.form.get("contact_value", "")
    target_price = request.form.get("target_price", type=int)
    min_drop_pct = request.form.get("min_drop_pct", type=int)

    if not sku or not contact_value:
        flash("SKU and contact value are required.")
        return redirect(url_for("watchlist"))

    session = _session()
    try:
        w = Watchlist(
            sku=sku,
            contact_type=contact_type,
            contact_value=contact_value,
            target_price=target_price,
            min_drop_pct=min_drop_pct,
            active=True,
        )
        session.add(w)
        session.commit()
        flash(f"Added {sku} to watchlist ({contact_type}:{contact_value}).")
    finally:
        session.close()
    return redirect(url_for("watchlist"))


@app.route("/watchlist/<sku>/remove", methods=["POST"])
def watchlist_remove(sku):
    """Remove a SKU from the watchlist."""
    session = _session()
    try:
        w = session.query(Watchlist).filter_by(sku=sku, active=True).first()
        if w:
            w.active = False
            session.commit()
            flash(f"Removed {sku} from watchlist.")
        else:
            flash(f"Not found: {sku}")
    finally:
        session.close()
    return redirect(url_for("watchlist"))


@app.route("/watchlist/<sku>/toggle", methods=["POST"])
def watchlist_toggle(sku):
    """Toggle watchlist item active status."""
    session = _session()
    try:
        w = session.query(Watchlist).filter_by(sku=sku).first()
        if w:
            w.active = not w.active
            session.commit()
            flash(f"{sku} {'enabled' if w.active else 'disabled'} in watchlist.")
        else:
            flash(f"Not found: {sku}")
    finally:
        session.close()
    return redirect(url_for("watchlist"))


@app.route("/products/<sku>/refresh", methods=["POST"])
def product_refresh(sku):
    """Re-scrape a single product's detail page."""
    session = _session()
    try:
        p = session.get(Product, sku)
        if p is None:
            return "Product not found", 404
        cat = session.get(Category, p.category_id) if p.category_id else None
        slug = cat.slug if cat else "smartphones"
    finally:
        session.close()

    # Run a detail-only scrape for this one URL via the pipeline's upsert path
    from .scraper.client import HttpClient
    from .scraper.parsers import parse_detail
    from .db import upsert_product, record_scraped_url
    import hashlib

    client = HttpClient()
    try:
        resp = client.get(p.url)
        d = parse_detail(resp.text)
        data = {
            "sku": sku,
            "url": p.url,
            "title": p.title,
            "brand": d.get("brand") or p.brand,
            "category_id": p.category_id,
            "price_kes": p.price_kes,
            "old_price_kes": p.old_price_kes,
            "discount_pct": p.discount_pct,
            "rating": p.rating,
            "review_count": p.review_count,
            "is_express": p.is_express,
            "is_official_store": p.is_official_store,
            "image_url": p.image_url,
            "description": d.get("description") or p.description,
        }
        # recompute content hash
        key = f"{data.get('title')}|{data.get('price_kes')}|{data.get('rating')}|{data.get('review_count')}"
        data["content_hash"] = hashlib.sha256(key.encode()).hexdigest()

        session = _session()
        try:
            prod, created = upsert_product(session, data)
            from .db import ProductSpec, ProductImage
            session.query(ProductSpec).filter_by(product_sku=prod.sku).delete()
            session.query(ProductImage).filter_by(product_sku=prod.sku).delete()
            for i, (k, v) in enumerate(d.get("specs", [])):
                session.add(ProductSpec(product_sku=prod.sku, key=k, value=v))
            for i, img in enumerate(d.get("images", [])):
                session.add(ProductImage(product_sku=prod.sku, url=img, position=i))
            record_scraped_url(session, p.url, "ok", resp.status_code)
            session.commit()
            flash(f"Refreshed {sku}: {prod.title[:50]}")
        finally:
            session.close()
    except Exception as exc:  # noqa: BLE001
        flash(f"Refresh failed for {sku}: {exc}")
    finally:
        client.close()

    return redirect(url_for("product_detail", sku=sku))


@app.route("/bulk/refresh", methods=["POST"])
def bulk_refresh():
    """Re-scrape selected products' detail pages."""
    skus = request.form.getlist("sku")
    if not skus:
        flash("No products selected.")
        return redirect(request.referrer or url_for("index"))

    from .scraper.client import HttpClient
    from .scraper.parsers import parse_detail
    from .db import upsert_product, record_scraped_url, ProductSpec, ProductImage
    import hashlib

    client = HttpClient()
    refreshed = 0
    failed = 0
    session = _session()
    try:
        for sku in skus:
            p = session.get(Product, sku)
            if p is None:
                failed += 1
                continue
            try:
                resp = client.get(p.url)
                d = parse_detail(resp.text)
                data = {
                    "sku": sku,
                    "url": p.url,
                    "title": p.title,
                    "brand": d.get("brand") or p.brand,
                    "category_id": p.category_id,
                    "price_kes": p.price_kes,
                    "old_price_kes": p.old_price_kes,
                    "discount_pct": p.discount_pct,
                    "rating": p.rating,
                    "review_count": p.review_count,
                    "is_express": p.is_express,
                    "is_official_store": p.is_official_store,
                    "image_url": p.image_url,
                    "description": d.get("description") or p.description,
                }
                key = f"{data.get('title')}|{data.get('price_kes')}|{data.get('rating')}|{data.get('review_count')}"
                data["content_hash"] = hashlib.sha256(key.encode()).hexdigest()

                prod, _ = upsert_product(session, data)
                session.query(ProductSpec).filter_by(product_sku=prod.sku).delete()
                session.query(ProductImage).filter_by(product_sku=prod.sku).delete()
                for i, (k, v) in enumerate(d.get("specs", [])):
                    session.add(ProductSpec(product_sku=prod.sku, key=k, value=v))
                for i, img in enumerate(d.get("images", [])):
                    session.add(ProductImage(product_sku=prod.sku, url=img, position=i))
                record_scraped_url(session, p.url, "ok", resp.status_code)
                refreshed += 1
            except Exception:  # noqa: BLE001
                failed += 1
        session.commit()
        flash(f"Bulk refresh: {refreshed} done, {failed} failed.")
    finally:
        session.close()
        client.close()

    return redirect(url_for("index"))


@app.route("/bulk/export/<fmt>", methods=["POST"])
def bulk_export(fmt):
    """Export selected products to JSON or CSV."""
    skus = request.form.getlist("sku")
    if not skus:
        flash("No products selected.")
        return redirect(request.referrer or url_for("index"))

    if fmt not in ("json", "csv"):
        return "Invalid format", 400

    import tempfile, os
    fd, path = tempfile.mkstemp(suffix=f".{fmt}", prefix="jumia_bulk_")
    os.close(fd)
    try:
        exported = _export_selected(fmt, path, skus)
        return send_file(path, as_attachment=True, download_name=f"jumia_bulk_{fmt}.{fmt}")
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _export_selected(fmt, path, skus):
    from .db import Product, Category
    session = _session()
    try:
        products = session.query(Product).filter(Product.sku.in_(skus)).all()
        if fmt == "json":
            data = [_product_dict(session, p) for p in products]
            with open(path, "w", encoding="utf-8") as f:
                import json
                json.dump(data, f, ensure_ascii=False, indent=2)
        else:
            fields = [
                "sku", "url", "title", "brand", "category_id", "price_kes",
                "old_price_kes", "discount_pct", "rating", "review_count",
                "is_express", "is_official_store", "image_url", "description",
                "scraped_at", "updated_at",
            ]
            import csv
            with open(path, "w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
                w.writeheader()
                for p in products:
                    w.writerow(_product_dict(session, p))
        return len(products)
    finally:
        session.close()


def _product_dict(session, p):
    return {
        "sku": p.sku,
        "url": p.url,
        "title": p.title,
        "brand": p.brand,
        "category_id": p.category_id,
        "price_kes": p.price_kes,
        "old_price_kes": p.old_price_kes,
        "discount_pct": p.discount_pct,
        "rating": p.rating,
        "review_count": p.review_count,
        "is_express": p.is_express,
        "is_official_store": p.is_official_store,
        "image_url": p.image_url,
        "description": p.description,
        "scraped_at": p.scraped_at.isoformat() if p.scraped_at else None,
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
        "specs": [(s.key, s.value) for s in p.specs],
        "images": [{"url": i.url, "position": i.position} for i in p.images],
    }


@app.route("/subscribers")
def subscribers():
    session = _session()
    try:
        subs = session.query(TelegramSubscriber).order_by(TelegramSubscriber.subscribed_at.desc()).all()
        active_count = session.query(TelegramSubscriber).filter_by(active=True).count()
        return render_template("subscribers.html", subs=subs, active_count=active_count)
    finally:
        session.close()


@app.route("/subscribers/<chat_id>/toggle", methods=["POST"])
def subscriber_toggle(chat_id):
    session = _session()
    try:
        sub = session.query(TelegramSubscriber).filter_by(chat_id=chat_id).one_or_none()
        if sub:
            sub.active = not sub.active
            session.commit()
            flash(f"Subscriber {chat_id} {'activated' if sub.active else 'deactivated'}.")
    finally:
        session.close()
    return redirect(url_for("subscribers"))


@app.route("/subscribers/<chat_id>/delete", methods=["POST"])
def subscriber_delete(chat_id):
    session = _session()
    try:
        sub = session.query(TelegramSubscriber).filter_by(chat_id=chat_id).one_or_none()
        if sub:
            session.delete(sub)
            session.commit()
            flash(f"Subscriber {chat_id} deleted.")
    finally:
        session.close()
    return redirect(url_for("subscribers"))


@app.route("/subscribers/send-alerts", methods=["POST"])
def send_alerts_route():
    from .telegram_bot import send_price_drop_alerts
    try:
        sent = send_price_drop_alerts()
        flash(f"Sent {sent} price-drop alerts to subscribers.")
    except Exception as exc:  # noqa: BLE001
        flash(f"Alert sending failed: {exc}")
    return redirect(url_for("subscribers"))


@app.route("/progress")
def progress_page():
    return render_template("progress.html", jobs=active_jobs)


@app.route("/export/<fmt>")
def export(fmt):
    session = _session()
    try:
        count = session.query(Product).count()
        if count == 0:
            return "No data to export", 400
    finally:
        session.close()

    if fmt not in ("json", "csv"):
        return "Invalid format", 400
    fd, path = tempfile.mkstemp(suffix=f".{fmt}", prefix="jumia_export_")
    os.close(fd)
    try:
        exported = export_products(fmt, path)
        return send_file(path, as_attachment=True, download_name=f"jumia_export.{fmt}")
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


if __name__ == "__main__":
    scheduler_mgr.start()
    app.run(host="127.0.0.1", port=5000, debug=False, use_reloader=False, threaded=True)
