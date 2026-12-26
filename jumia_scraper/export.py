"""Export scraped products to JSON or CSV."""
from __future__ import annotations

import csv
import json
from typing import Iterable

from .db import get_session, Product, Category


def _product_dict(session, p: Product) -> dict:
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


def export_products(fmt: str, path: str, categories: Iterable[str] | None = None) -> int:
    session = get_session()
    try:
        q = session.query(Product)
        if categories:
            cat_ids = [c.id for c in session.query(Category).filter(Category.slug.in_(categories)).all()]
            q = q.filter(Product.category_id.in_(cat_ids))
        products = q.all()
        if fmt == "json":
            data = [_product_dict(session, p) for p in products]
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        elif fmt == "csv":
            fields = [
                "sku", "url", "title", "brand", "category_id", "price_kes",
                "old_price_kes", "discount_pct", "rating", "review_count",
                "is_express", "is_official_store", "image_url", "description",
                "scraped_at", "updated_at",
            ]
            with open(path, "w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
                w.writeheader()
                for p in products:
                    w.writerow(_product_dict(session, p))
        else:
            raise ValueError(f"unsupported format: {fmt}")
        return len(products)
    finally:
        session.close()
