"""HTML parsers for Jumia Kenya listing and detail pages."""
from __future__ import annotations

import json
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


def _parse_price(text: str) -> Optional[int]:
    """Parse KSh price string to int."""
    if not text:
        return None
    digits = re.sub(r"[^\d]", "", str(text))
    return int(digits) if digits else None


def _extract_store_data(html: str) -> dict | None:
    """Extract __STORE__ JSON object from Jumia's embedded JavaScript."""
    soup = BeautifulSoup(html, "html.parser")
    for script in soup.find_all("script"):
        if script.string and "__STORE__=" in script.string:
            try:
                idx = script.string.find("__STORE__=")
                if idx >= 0:
                    json_str = script.string[idx + len("__STORE__="):]
                    json_str = json_str.rstrip("; \t\n\r")
                    return json.loads(json_str)
            except Exception:
                pass
            break
    return None


def _parse_store_data(store_data: dict) -> dict:
    """Extract product data from Jumia's __STORE__ JavaScript object."""
    data: dict = {}

    # --- Get product from products array ---
    try:
        simples = store_data.get("products", [])
        if not simples:
            return data
        p = simples[0]  # First product
    except Exception:
        return data

    # --- Brand ---
    if p.get("brand"):
        data["brand"] = p["brand"]

    # --- Title ---
    if p.get("displayName"):
        data["title"] = p["displayName"]

    # --- Price ---
    prices = p.get("prices", {})
    if prices.get("price"):
        data["price_kes"] = _parse_price(prices.get("price"))
    if prices.get("oldPrice"):
        data["old_price_kes"] = _parse_price(prices.get("oldPrice"))

    # --- Discount ---
    if prices.get("discount"):
        m = re.search(r"(\d+)", str(prices.get("discount")))
        if m:
            data["discount_pct"] = int(m.group(1))

    # --- Rating ---
    rating = p.get("rating", {})
    if isinstance(rating, dict):
        if rating.get("average"):
            data["rating"] = float(rating["average"])
        if rating.get("totalRatings"):
            data["review_count"] = int(rating["totalRatings"])

    # --- Image URL ---
    if p.get("image"):
        data["image_url"] = p["image"]

    # --- Images ---
    images_list = p.get("images", [])
    img_urls = []
    for img in images_list:
        if isinstance(img, dict):
            url = img.get("img") or img.get("url") or img.get("src")
            if url and url not in img_urls:
                img_urls.append(url)
        elif isinstance(img, str) and img not in img_urls:
            img_urls.append(img)
    if img_urls:
        data["images"] = img_urls

    # --- Specs ---
    specs = []
    if p.get("specs"):
        for s in p["specs"]:
            if isinstance(s, dict) and s.get("key") and s.get("value"):
                specs.append((s["key"], s["value"]))
    if specs:
        data["specs"] = specs

    # --- Stock status ---
    try:
        for s in p.get("simples", []):
            stock_info = s.get("stockInfo", {})
            if stock_info:
                text = stock_info.get("text", "").lower()
                stock_type = stock_info.get("type", "").lower()
                if "out of stock" in text or "out-of-stock" in text:
                    data["stock_status"] = "out_of_stock"
                elif "in stock" in text or "in-stock" in text:
                    data["stock_status"] = "in_stock"
                elif "limited" in text or "few" in text:
                    data["stock_status"] = "limited_stock"
                elif stock_type:
                    data["stock_status"] = stock_type
                break
    except Exception:
        pass

    return data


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
            "review_count": _int(reviews_el.get_text() if reviews_el else None),
            "image_url": image_url,
            "is_express": bool(art.select_one("span.bdg._xprs")),
            "is_official_store": bool(art.select_one("span.bdg._ofcl")),
        })
    return items


def parse_detail(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    data: dict = {}

    # --- Extract __STORE__ JSON from page (Jumia embeds product data here) ---
    try:
        store_data = _extract_store_data(html)
    except Exception:
        store_data = None

    if store_data:
        data = _parse_store_data(store_data)

    # --- brand: fallback from HTML markup ---
    if not data.get("brand"):
        brand_el = (
            soup.select_one('[itemprop="brand"]')
            or soup.select_one("a[href*='/brand/']")
            or soup.select_one(".brand")
        )
        if brand_el:
            data["brand"] = brand_el.get_text(strip=True) or None

    # --- description: multiple fallbacks ---
    if not data.get("description"):
        desc_el = (
            soup.select_one("#description")
            or soup.select_one(".markup.-mhm.-pvxs")
            or soup.select_one("[class*='markup']")
        )
        if desc_el:
            data["description"] = desc_el.get_text(" ", strip=True)

    # --- specs: Jumia uses tables with label/value pairs ---
    if not data.get("specs"):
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

    # --- images: product gallery (avoid lazy placeholder SVGs) ---
    if not data.get("images"):
        imgs = []
        for img in soup.select("img"):
            src = img.get("src") or img.get("data-src") or img.get("data-lazy")
            if not src or src in imgs:
                continue
            if "jumia.is" in src or "/product/" in src:
                imgs.append(src)
        data["images"] = imgs

    # --- Seller name ---
    seller_el = None
    for sel in ['[itemprop="seller"]', '.seller', "[class*='seller']", "a[href*='/seller/']"]:
        els = soup.select(sel)
        for el in els:
            if el.name not in ("script", "style"):
                seller_el = el
                break
        if seller_el:
            break
    if seller_el:
        data["seller_name"] = seller_el.get_text(strip=True) or None
    else:
        sold_text = soup.find(string=lambda t: t and ("sold by" in t.lower() or "jumia express" in t.lower()))
        if sold_text:
            data["seller_name"] = sold_text.strip()

    # --- Stock status ---
    stock_el = None
    for sel in ['[itemprop="availability"]', ".stock", "[class*='stock']", ".availability", "[class*='availability']"]:
        els = soup.select(sel)
        for el in els:
            if el.name not in ("script", "style"):
                stock_el = el
                break
        if stock_el:
            break
    if stock_el:
        stock_text = stock_el.get_text(strip=True).lower()
        if "out of stock" in stock_text or "out-of-stock" in stock_text:
            data["stock_status"] = "out_of_stock"
        elif "in stock" in stock_text or "in-stock" in stock_text:
            data["stock_status"] = "in_stock"
        elif "limited" in stock_text or "low stock" in stock_text:
            data["stock_status"] = "limited_stock"
        else:
            data["stock_status"] = stock_text

    # --- Shipping info ---
    shipping_el = None
    for sel in ['[itemprop="shippingDetails"]', ".shipping", "[class*='shipping']", ".delivery", "[class*='delivery']"]:
        els = soup.select(sel)
        for el in els:
            if el.name not in ("script", "style"):
                shipping_el = el
                break
        if shipping_el:
            break
    if shipping_el:
        shipping_text = shipping_el.get_text(strip=True)
        if len(shipping_text) < 300 and ("shipping" in shipping_text.lower() or "delivery" in shipping_text.lower() or "ksh" in shipping_text.lower()):
            data["shipping_info"] = shipping_text
    else:
        for text_node in soup.find_all(string=True):
            text = text_node.strip()
            if text and ("free shipping" in text.lower() or "free delivery" in text.lower() or ("shipping" in text.lower() and "ksh" in text.lower())):
                if len(text) < 200:
                    data["shipping_info"] = text
                    break

    # --- Return policy ---
    return_el = None
    for sel in ['[itemprop="returnPolicy"]', ".return-policy", "[class*='return-policy']", ".return-policy-info"]:
        els = soup.select(sel)
        for el in els:
            if el.name not in ("script", "style"):
                return_el = el
                break
        if return_el:
            data["return_policy"] = return_el.get_text(strip=True) or None

    # --- Warranty ---
    warranty_el = None
    for sel in ['[itemprop="warranty"]', ".warranty", "[class*='warranty']"]:
        els = soup.select(sel)
        for el in els:
            if el.name not in ("script", "style"):
                warranty_el = el
                break
        if warranty_el:
                data["warranty"] = warranty_el.get_text(strip=True) or None
        else:
            for row in soup.select("table tr, .markup.-mhm.-pvxs tr"):
                cells = row.find_all(["td", "th", "dt", "dd"])
                if len(cells) >= 2:
                    k = cells[0].get_text(strip=True).lower()
                    v = cells[1].get_text(strip=True)
                    if "warranty" in k:
                        data["warranty"] = v
                        break

    return data


def find_next_page_url(html: str, current_page: int) -> Optional[str]:
    """Find the URL for page N+1 from a listing page."""
    soup = BeautifulSoup(html, "html.parser")
    target = f"page={current_page + 1}"
    for a in soup.select("a"):
        href = a.get("href") or ""
        if target in href:
            return urljoin(BASE_URL + "/", href)
    return None
