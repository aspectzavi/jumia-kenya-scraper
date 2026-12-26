"""Category page walker with pagination."""
from __future__ import annotations

from typing import Iterator

import re

from .client import HttpClient
from .parsers import parse_listing, find_next_page_url


def iter_category_pages(client: HttpClient, slug: str, max_pages: int | None = None, all_pages: bool = False, start_page: int = 1):
    """Yield (page_number, list_of_products) for a category."""
    limit = max_pages if max_pages is not None else (10_000 if all_pages else 1)
    # Walk from page 1 to start_page-1 to obtain the correct pagination URL, but don't yield.
    url = f"https://www.jumia.co.ke/{slug}/"
    page = 1
    seen_first: set[str] = set()
    # advance to start_page
    while page < start_page:
        resp = client.get(url)
        nxt = find_next_page_url(resp.text, page)
        if not nxt:
            break
        url = nxt
        page += 1
    while page <= limit:
        resp = client.get(url)
        products = parse_listing(resp.text)
        if not products:
            break
        first_sku = products[0]["sku"]
        if first_sku in seen_first:
            break
        seen_first.add(first_sku)
        yield page, products

        next_url = find_next_page_url(resp.text, page)
        if not next_url:
            break
        url = next_url
        page += 1


def discover_categories(client: HttpClient) -> list[str]:
    """Discover top-level category slugs from the Jumia homepage."""
    resp = client.get("https://www.jumia.co.ke/")
    html = resp.text
    slugs: set[str] = set()
    for m in re.finditer(r'href="/([a-z0-9-]+)/"', html):
        slug = m.group(1)
        # skip non-category paths
        if slug in {"customer", "cart", "assets_he", "assets_hy"}:
            continue
        if "-" in slug or len(slug) > 30:
            # likely a product/collection slug; keep only simple category slugs
            pass
        slugs.add(slug)
    return sorted(slugs)
