"""Offline parser unit tests using saved HTML fixture."""
import os
from jumia_scraper.scraper.parsers import parse_listing, find_next_page_url


FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "smartphones_page1.html")


def test_parse_listing_count():
    html = open(FIXTURE).read()
    items = parse_listing(html)
    assert len(items) > 0, "expected at least one product card"
    print("products parsed:", len(items))


def test_parse_listing_fields():
    html = open(FIXTURE).read()
    items = parse_listing(html)
    first = items[0]
    assert first["sku"]
    assert first["title"]
    assert "jumia.co.ke" in first["url"]
    assert first["url"].endswith(".html")
    assert first["price_kes"] is not None or first["old_price_kes"] is not None
    print("first product:", first["sku"], first["title"][:50], first["price_kes"])


def test_find_next_page_url():
    html = open(FIXTURE).read()
    url = find_next_page_url(html, 1)
    assert url is not None, "expected a next page link"
    assert "page=2" in url
    print("next page:", url)


def test_unique_skus():
    html = open(FIXTURE).read()
    items = parse_listing(html)
    skus = [i["sku"] for i in items]
    assert len(skus) == len(set(skus)), "duplicate SKUs found"
    print("unique SKUs:", len(set(skus)))
