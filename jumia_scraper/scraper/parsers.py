"""HTML parsers for Jumia Kenya listing and detail pages."""
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..config import BASE_URL


def _int(text: Optional[str]) -> Optional[int]:
    if not text:
        return None
    digits = re.sub(r"[^\d]", "", text)
    return int(digits) if digits else None


def _float(text: Optional[str]) -> Optional[float]:
    if not text:
        return None
    m = re.search(r"[\d.]+", text)
    return float(m.group(0)) if m else None


def parse_listing(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    items: list[dict] = []
    for art in soup.select("article.c-prd"):
        a = art.select_one("a.core")
        if not a or not a.get("href"):
            continue
        href = a["href"]
        url = urljoin(BASE_URL + "/", href)
        sku = href.rstrip("/").rsplit("-", 1)[-1].replace(".html", "")
        title_el = art.select_one("h3.name")
        price_el = art.select_one("div.prc")
        old_el = art.select_one("div.old")
        rating_el = art.select_one("span.rv-avg")
        reviews_el = art.select_one("span.rv-cnt")
        img_el = art.select_one("img.img")
        image_url = None
        if img_el:
            image_url = img_el.get("src") or img_el.get("data-src")
        items.append({
            "sku": sku,
            "url": url,
            "title": title_el.get_text(strip=True) if title_el else "",
            "price_kes": _int(price_el.get_text() if price_el else None),
            "old_price_kes": _int(old_el.get_text() if old_el else None),
            "rating": _float(rating_el.get_text() if rating_el else None),
            "review_count": _int(reviews_el.get_text() if reviews_el else None) or 0,
            "image_url": image_url,
            "is_express": bool(art.select_one("span.bdg._xprs")),
            "is_official_store": bool(art.select_one("span.bdg._ofcl")),
        })
    # compute discount pct
    for it in items:
        if it["price_kes"] and it["old_price_kes"] and it["old_price_kes"] > it["price_kes"]:
            it["discount_pct"] = round((1 - it["price_kes"] / it["old_price_kes"]) * 100)
        else:
            it["discount_pct"] = None
    return items


def find_next_page_url(html: str, current_page: int) -> Optional[str]:
    soup = BeautifulSoup(html, "html.parser")
    # look for a link to page+1
    target = f"page={current_page + 1}"
    for a in soup.select("a"):
        href = a.get("href") or ""
        if target in href:
            return urljoin(BASE_URL + "/", href)
    return None


def parse_detail(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    data: dict = {}

    # brand: breadcrumb or product-brand meta
    brand_el = (
        soup.select_one('[itemprop="brand"]')
        or soup.select_one("a[href*='/brand/']")
        or soup.select_one(".brand")
    )
    if brand_el:
        data["brand"] = brand_el.get_text(strip=True) or None

    # description: multiple fallbacks
    desc_el = (
        soup.select_one("#description")
        or soup.select_one(".markup.-mhm.-pvxs")
        or soup.select_one("[class*='markup']")
    )
    if desc_el:
        data["description"] = desc_el.get_text(" ", strip=True)

    # specs: Jumia uses tables with label/value pairs
    specs: list[tuple[str, str]] = []
    selectors = [
        "table tr",
        ".markup.-mhm.-pvxs tr",
        "[class*='specification'] tr",
        "[class*='spec'] tr",
        ".product-specs tr",
    ]
    seen_rows = set()
    for sel in selectors:
        for row in soup.select(sel):
            cells = row.find_all(["td", "th", "dt", "dd"])
            if len(cells) >= 2:
                k = cells[0].get_text(strip=True)
                v = cells[1].get_text(strip=True)
                key = (k, v)
                if k and v and key not in seen_rows:
                    seen_rows.add(key)
                    specs.append(key)
    data["specs"] = specs

    # images: product gallery (avoid lazy placeholder SVGs)
    imgs = []
    for img in soup.select("img"):
        src = img.get("src") or img.get("data-src") or img.get("data-lazy")
        if not src or src in imgs:
            continue
        if "jumia.is" in src or "/product/" in src:
            imgs.append(src)
    data["images"] = imgs
    return data
