# Jumia Kenya Scraper — Build Plan

## 1. Site study (jumia.co.ke)

### URL patterns
- Category listing: `https://www.jumia.co.ke/<category-slug>/` (e.g. `/smartphones/`, `/groceries/`, `/bedding-set-collections/`).
- Pagination: `?page=N` (1-based). Last page is discoverable from pagination links in the page footer.
- Product detail: `https://www.jumia.co.ke/<slug>-<sku>.html` (e.g. `...-330069561.html`).
- Search: `https://www.jumia.co.ke/catalog/?q=<term>` (robots disallow `q=` — avoid).
- Filters/facets are query params (`color=`, `price=`, …) but robots disallows most; stick to plain category pages.

### robots.txt rules (must respect)
- Crawl rate: **< 200 requests/minute**, identify bot with owner URL/contact in User-Agent.
- Fake UA / multi-IP abuse blocked.
- Disallowed: `/customer/`, `/cart/`, `/catalog/`, `/fragment/`, `/mobapi/`, `/en/`, most facet params, `*/all-products/`.
- Allowed category pages and product pages (`.html$`).
- Sitemaps available: `https://static.jumia.co.ke/index-sitemap.xml`, `https://www.jumia.co.ke/slp/nc/sitemap/sitemap.xml`.

### Product card fields (listing page)
Each `<article class="c-prd">`:
- Product URL (`a.core` href) — contains SKU at end (`-<id>.html`)
- Image URL (`img.img` src / data-src for lazy)
- Title (`h3.name`)
- Rating (`span.rv-avg`) and review count (`span.rv-cnt`)
- Current price (`div.prc`)
- Old price (`div.old`) and discount badge (`div.bdg._dsct`)
- Tags: Jumia Express (`span.bdg._xprs`), Official Store (`span.bdg._ofcl`)
- SKU (from URL or `form.atc action` path)
- Add-to-cart form action contains product id.

### Product detail page (to scrape for full data)
- Full description, specs table, seller info, all images, shipping info, reviews.
- SKU, brand, category breadcrumb.

### Pagination
- `?page=N`. Detect "next" link; stop when no `?page=N+1` link or page returns identical/empty product list.
- Page size ~48 items.

### Anti-bot / rate
- Use a clear, identifying User-Agent with contact email.
- Throttle to ~1 req/sec (well under 200 RPM).
- Respect `Retry-After` / 429 / 503; exponential backoff.
- No headless-browser needed for listing (server-rendered HTML). Use requests + BeautifulSoup (or httpx).
- Cookies banner: not blocking content; can accept via cookie jar.

## 2. Architecture

```
jumia_scraper/
├── config.py            # categories list, DB URL, rate limits, UA
├── db.py                # SQLAlchemy models + upsert helpers
├── scraper/
│   ├── client.py        # httpx client, retries, throttling, robots check
│   ├── parsers.py       # listing + detail parsers
│   ├── category.py      # category page walker (pagination)
│   └── product.py       # product detail fetcher
├── pipeline.py          # orchestrator: category -> pages -> products -> db
├── cli.py               # argparse: --category, --all, --pages, --all-pages, --detail
├── scheduler.py         # optional cron/loop
├── requirements.txt
└── README.md
```

## 3. Database schema (PostgreSQL or SQLite)

Tables:
- `categories(id, slug, name, parent_id, url, last_scraped_at)`
- `products(sku PK, url, title, brand, category_id FK, price_kes, old_price_kes, discount_pct, rating, review_count, is_express, is_official_store, image_url, description, scraped_at, updated_at)`
- `product_images(product_sku FK, url, position)`
- `product_specs(product_sku FK, key, value)`
- `scrape_runs(id, started_at, finished_at, category, pages_scraped, products_new, products_updated, status, error)`
- `scraped_urls(url PK, status, last_status_code, scraped_at)` — dedup/audit log.

Indexes: products(sku), products(category_id), products(updated_at).

## 4. Dedup / "skip already scraped" strategy

Three layers:
1. **URL-level**: `scraped_urls` table records every fetched URL with status code + timestamp. Before fetching, check; skip if `status='ok'` and `scraped_at` within TTL (e.g. 24h). Force refresh with `--force`.
2. **SKU-level**: `products.sku` is PK. Use `INSERT ... ON CONFLICT (sku) DO UPDATE SET ... WHERE products.updated_at < EXCLUDED.updated_at` (upsert) so re-scrapes update changed fields (price drops) instead of duplicating.
3. **Run-level**: each `scrape_runs` row; resume interrupted runs by reading last completed page from `scrape_runs.pages_scraped`.
4. Optional content hash (title+price+rating) to skip no-op updates and avoid bumping `updated_at`.

CLI flags:
- `--skip-existing` (default on): skip products whose SKU already in DB and scraped within TTL.
- `--force`: re-scrape everything.
- `--max-age 24h`: TTL for "fresh".

## 5. CLI / usage

```
# single category, first 3 pages
python -m jumia_scraper --category smartphones --pages 3

# single category, all pages
python -m jumia_scraper --category smartphones --all-pages

# all categories, 2 pages each
python -m jumia_scraper --all --pages 2

# all categories, all pages (long run)
python -m jumia_scraper --all --all-pages

# include product detail enrichment
python -m jumia_scraper --category smartphones --pages 5 --detail

# refresh stale data
python -m jumia_scraper --all --all-pages --max-age 12h
```

Categories source: a curated list in config.py (top-level slugs) OR auto-discover from homepage nav / sitemap. Provide `--discover` to crawl sitemap for category slugs.

## 6. Concurrency & politeness
- Single worker by default; optional `--concurrency N` (cap 4) with a shared token-bucket rate limiter (≤ 1.5 req/s total).
- Per-host connection pool, HTTP/2 if supported.
- Retries: 3 with backoff on 5xx/429/timeouts.
- Checkpoint after each page (commit to DB) so crashes don't lose progress.

## 7. Data quality
- Parse prices as integers (strip "KSh", commas).
- Normalize rating to float, review count to int.
- Store raw HTML snapshot (optional, gzipped) for re-parsing without re-fetching — `raw_html` column or separate `snapshots/` dir keyed by URL hash.
- Validate required fields; log + skip malformed cards rather than crash.

## 8. Testing plan
- Unit tests for parsers on saved HTML fixtures (offline).
- Integration test against a single page with `--pages 1`.
- Dry-run mode `--dry-run` prints what would be inserted without writing.
- Verify dedup: run twice, second run should report 0 new / N skipped.

## 9. Phases / milestones
1. **Phase 1 — Scaffold + DB** (models, migrations, CLI skeleton). 
2. **Phase 2 — Listing scraper** (single category, N pages, parse cards, upsert products). 
3. **Phase 3 — Dedup layer** (scraped_urls, TTL, skip logic, resume).
4. **Phase 4 — All categories + discovery** (config list + sitemap discovery).
5. **Phase 5 — Detail enrichment** (specs, description, images).
6. **Phase 6 — Hardening** (retries, rate limit, checkpoints, tests, logging).

## 10. Risks & mitigations
- Layout changes break selectors → keep selectors in one `selectors.py`, add fixture tests, alert on 0 products/page.
- IP blocking → respect 200 RPM, identify UA, backoff; offer proxy support via env.
- Duplicate SKUs across categories → products table PK on SKU; category via join table if a product appears in multiple cats.
- Pagination end detection → stop on empty page OR no next link OR repeated first-product URL.
- Currency/locale → KSh only on .co.ke; fine.

## 11. Sample implementation snippet (listing parser)

```python
import re, httpx
from bs4 import BeautifulSoup

BASE = "https://www.jumia.co.ke"
UA = "JumiaKEScraper/1.0 (+https://example.com/contact)"

def fetch(url):
    r = httpx.get(url, headers={"User-Agent": UA}, timeout=30, follow_redirects=True)
    r.raise_for_status()
    return r.text

def parse_listing(html):
    soup = BeautifulSoup(html, "lxml")
    items = []
    for art in soup.select("article.c-prd"):
        a = art.select_one("a.core")
        sku = a["href"].rsplit("-", 1)[-1].replace(".html", "")
        price = art.select_one("div.prc")
        old = art.select_one("div.old")
        rating = art.select_one("span.rv-avg")
        reviews = art.select_one("span.rv-cnt")
        img = art.select_one("img.img")
        items.append({
            "sku": sku,
            "url": BASE + a["href"],
            "title": art.select_one("h3.name").get_text(strip=True),
            "price_kes": int(re.sub(r"\D", "", price.text)) if price else None,
            "old_price_kes": int(re.sub(r"\D", "", old.text)) if old else None,
            "rating": float(rating.text.strip()) if rating else None,
            "review_count": int(re.sub(r"\D", "", reviews.text)) if reviews else 0,
            "image_url": img["src"] if img else None,
            "is_express": bool(art.select_one("span.bdg._xprs")),
            "is_official_store": bool(art.select_one("span.bdg._ofcl")),
        })
    return items
```

## 12. Next steps
- Decide DB (SQLite for local / Postgres for scale) and Python version (3.10+).
- Confirm category slug list or enable sitemap discovery.
- Set contact email in UA before running (robots requirement).
- Build Phase 1 scaffold.
