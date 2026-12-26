"""Playwright-based scraper for Jumia Kenya product detail pages.

Jumia renders product pages heavily with JavaScript, so httpx + BeautifulSoup
cannot capture many fields (specs, images, seller, stock status, shipping,
return policy, warranty). This module uses Playwright to render pages fully
and extract all available product data.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from playwright.async_api import async_playwright

logger = logging.getLogger("jumia_scraper.playwright")


async def scrape_product_detail(url: str, headless: bool = True) -> dict[str, str | int | list[str] | list[dict[str, str]]]:
    """Scrape a single product detail page using Playwright.

    Returns a dict with all available product fields:
        sku, url, title, brand, seller_name, price_kes, old_price_kes,
        discount_pct, rating, review_count, is_express, is_official_store,
        stock_status, shipping_info, return_policy, warranty, image_url,
        description, images (list), specs (list of {key, value})
    """
    result: dict[str, str | int | list[str] | list[dict[str, str]]] = {
        "sku": "",
        "url": url,
        "title": "",
        "brand": None,
        "seller_name": None,
        "price_kes": None,
        "old_price_kes": None,
        "discount_pct": None,
        "rating": None,
        "review_count": None,
        "is_express": False,
        "is_official_store": False,
        "stock_status": None,
        "shipping_info": None,
        "return_policy": None,
        "warranty": None,
        "image_url": None,
        "description": None,
        "images": [],
        "specs": [],
    }

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless)
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            locale="en-KE",
        )
        page = await context.new_page()

        try:
            await page.goto(url, wait_until="networkidle", timeout=30000)

            # Wait for product title to confirm page loaded
            try:
                await page.wait_for_selector("h1", timeout=10000)
            except Exception:
                logger.warning("Page %s did not load product title in time", url)

            # Extract title
            title_el = await page.query_selector("h1")
            if title_el:
                result["title"] = await title_el.inner_text()

            # Extract SKU from URL
            result["sku"] = url.rstrip("/").rsplit("-", 1)[-1].replace(".html", "")

            # Price
            price_el = await page.query_selector("span.-b, .-b, .price")
            if price_el:
                price_text = await price_el.inner_text()
                result["price_kes"] = _parse_price(price_text)

            old_price_el = await page.query_selector("span.-o, .-o")
            if old_price_el:
                old_price_text = await old_price_el.inner_text()
                result["old_price_kes"] = _parse_price(old_price_text)

            # Discount
            disc_el = await page.query_selector(".bdg._dsct, .bdg._dsct.-s")
            if disc_el:
                disc_text = await disc_el.inner_text()
                disc_match = re.search(r"(\d+)%", disc_text)
                if disc_match:
                    result["discount_pct"] = int(disc_match.group(1))

            # Rating
            rating_el = await page.query_selector(".-rvw, .rv-avg, .stars .s")
            if rating_el:
                rating_text = await rating_el.inner_text()
                rating_match = re.search(r"([\d.]+)", rating_text)
                if rating_match:
                    result["rating"] = float(rating_match.group(1))

            # Review count
            rev_el = await page.query_selector(".-pl .-rvw-count, .rv-cnt, .reviews")
            if rev_el:
                rev_text = await rev_el.inner_text()
                rev_match = re.search(r"[\d,]+", rev_text)
                if rev_match:
                    result["review_count"] = int(rev_match.group(0).replace(",", ""))

            # Badges: Jumia Express, Official Store
            badges_el = await page.query_selector_all(".bdg")
            for badge in badges_el:
                badge_text = await badge.inner_text()
                if "Express" in badge_text:
                    result["is_express"] = True
                if "Official" in badge_text:
                    result["is_official_store"] = True

            # Seller name
            seller_el = await page.query_selector(".seller, [class*='seller'], [data-testid='seller']")
            if seller_el:
                result["seller_name"] = (await seller_el.inner_text()).strip() or None

            # Image URL
            img_el = await page.query_selector(".image img, .-fw.-fh img, img[itemprop='image']")
            if img_el:
                src = await img_el.get_attribute("src") or await img_el.get_attribute("data-src")
                if src:
                    result["image_url"] = src

            # All images
            all_imgs = await page.query_selector_all(".image img, .-fw.-fh img, img[itemprop='image']")
            for img_el in all_imgs:
                src = await img_el.get_attribute("src") or await img_el.get_attribute("data-src")
                if src and src not in result["images"]:
                    result["images"].append(src)

            # Description
            desc_el = await page.query_selector("#description, .markup.-mhm.-pvxs, [class*='description']")
            if desc_el:
                result["description"] = (await desc_el.inner_text()).strip()

            # Specs table
            specs_rows = await page.query_selector_all("table tr, .markup.-mhm.-pvxs tr")
            specs_list = []
            for row in specs_rows:
                cells = row.query_selector_all("td, th")
                if len(cells) >= 2:
                    key = (await cells[0].inner_text()).strip()
                    val = (await cells[1].inner_text()).strip()
                    if key and val:
                        specs_list.append({"key": key, "value": val})
            if specs_list:
                result["specs"] = specs_list

            # Stock status
            stock_el = await page.query_selector(".stock, [class*='stock'], [class*='availability']")
            if stock_el:
                stock_text = (await stock_el.inner_text()).strip().lower()
                if "out of stock" in stock_text:
                    result["stock_status"] = "out_of_stock"
                elif "in stock" in stock_text:
                    result["stock_status"] = "in_stock"
                elif "limited" in stock_text or "few" in stock_text:
                    result["stock_status"] = "limited_stock"

            # Shipping info
            shipping_el = await page.query_selector(".shipping, [class*='shipping'], .delivery, [class*='delivery']")
            if shipping_el:
                shipping_text = (await shipping_el.inner_text()).strip()
                if shipping_text:
                    result["shipping_info"] = shipping_text

            # Return policy
            return_el = await page.query_selector(".return-policy, [class*='return-policy'], [itemprop='returnPolicy']")
            if return_el:
                ret_text = (await return_el.inner_text()).strip()
                if ret_text:
                    result["return_policy"] = ret_text

            # Warranty
            warranty_el = await page.query_selector(".warranty, [class*='warranty'], [itemprop='warranty']")
            if warranty_el:
                warranty_text = (await warranty_el.inner_text()).strip()
                if warranty_text:
                    result["warranty"] = warranty_text

        except Exception as exc:
            logger.exception("Error scraping %s: %s", url, exc)
        finally:
            await browser.close()

        return result


def _parse_price(text: str) -> int | None:
    """Parse KSh price string to int."""
    if not text:
        return None
    digits = re.sub(r"[^\d]", "", str(text))
    return int(digits) if digits else None
