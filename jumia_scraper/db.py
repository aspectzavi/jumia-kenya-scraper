"""SQLAlchemy models and upsert helpers for the Jumia scraper."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
)
from sqlalchemy.orm import DeclarativeBase, Session, relationship, sessionmaker

from .config import BASE_URL, DATABASE_URL, DB_POOL_SIZE, DB_MAX_OVERFLOW, DB_POOL_TIMEOUT


class Base(DeclarativeBase):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Category(Base):
    __tablename__ = "categories"

    id = Column(Integer, primary_key=True, autoincrement=True)
    slug = Column(String(128), unique=True, nullable=False, index=True)
    name = Column(String(256))
    parent_id = Column(Integer, ForeignKey("categories.id"), nullable=True)
    url = Column(String(512))
    last_scraped_at = Column(DateTime(timezone=True), nullable=True)

    products = relationship("Product", back_populates="category")


class Product(Base):
    __tablename__ = "products"

    sku = Column(String(128), primary_key=True)
    url = Column(String(1024), nullable=False)
    title = Column(String(512), nullable=False)
    brand = Column(String(256))
    seller_name = Column(String(256))  # Who's selling the product
    category_id = Column(Integer, ForeignKey("categories.id"), nullable=True, index=True)
    price_kes = Column(Integer)
    old_price_kes = Column(Integer)
    discount_pct = Column(Integer)
    rating = Column(Float)
    review_count = Column(Integer, default=0)
    is_express = Column(Boolean, default=False)
    is_official_store = Column(Boolean, default=False)
    stock_status = Column(String(64))  # in_stock, out_of_stock, limited_stock
    shipping_info = Column(String(256))  # Free shipping, delivery time, etc.
    return_policy = Column(String(256))  # Return window, conditions
    warranty = Column(String(256))  # Warranty period and type
    image_url = Column(String(1024))
    description = Column(Text)
    content_hash = Column(String(64))
    scraped_at = Column(DateTime(timezone=True), default=_now)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now)

    category = relationship("Category", back_populates="products")
    images = relationship("ProductImage", back_populates="product", cascade="all, delete-orphan")
    specs = relationship("ProductSpec", back_populates="product", cascade="all, delete-orphan")
    price_history = relationship(
        "PriceHistory", back_populates="product", cascade="all, delete-orphan", order_by="PriceHistory.observed_at.desc()"
    )


class ProductImage(Base):
    __tablename__ = "product_images"

    id = Column(Integer, primary_key=True, autoincrement=True)
    product_sku = Column(String(128), ForeignKey("products.sku"), nullable=False, index=True)
    url = Column(String(1024), nullable=False)
    position = Column(Integer, default=0)

    product = relationship("Product", back_populates="images")


class ProductSpec(Base):
    __tablename__ = "product_specs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    product_sku = Column(String(128), ForeignKey("products.sku"), nullable=False, index=True)
    key = Column(String(256), nullable=False)
    value = Column(Text)

    product = relationship("Product", back_populates="specs")


class ScrapeRun(Base):
    __tablename__ = "scrape_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    started_at = Column(DateTime(timezone=True), default=_now)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    category = Column(String(128))
    pages_scraped = Column(Integer, default=0)
    products_new = Column(Integer, default=0)
    products_updated = Column(Integer, default=0)
    status = Column(String(32), default="running")  # running | done | failed
    error = Column(Text)


class ScrapedUrl(Base):
    __tablename__ = "scraped_urls"

    url = Column(String(1024), primary_key=True)
    status = Column(String(32))  # ok | error | skipped
    status_code = Column(Integer)
    scraped_at = Column(DateTime(timezone=True), default=_now)


# Engine / session factory
# For PostgreSQL, use connection pooling; SQLite ignores pool args.
_is_sqlite = DATABASE_URL.startswith("sqlite")
_engine_kwargs: dict = {}
if not _is_sqlite:
    _engine_kwargs.update(
        pool_size=DB_POOL_SIZE,
        max_overflow=DB_MAX_OVERFLOW,
        pool_timeout=DB_POOL_TIMEOUT,
        pool_pre_ping=True,
    )

engine = create_engine(DATABASE_URL, echo=False, future=True, **_engine_kwargs)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def init_db() -> None:
    """Create all tables if they don't exist."""
    Base.metadata.create_all(engine)


def get_session() -> Session:
    return SessionLocal()


def upsert_product(session: Session, data: dict) -> tuple[Product, bool]:
    """Insert or update a product. Returns (product, created)."""
    sku = data["sku"]
    existing = session.get(Product, sku)
    created = existing is None
    if created:
        prod = Product(sku=sku)
        session.add(prod)
    else:
        prod = existing

    for field in (
        "url", "title", "brand", "seller_name", "category_id", "price_kes",
        "old_price_kes", "discount_pct", "rating", "review_count",
        "is_express", "is_official_store", "stock_status", "shipping_info",
        "return_policy", "warranty", "image_url", "description",
        "content_hash",
    ):
        if field in data and data[field] is not None:
            setattr(prod, field, data[field])

    prod.updated_at = _now()
    if created:
        prod.scraped_at = _now()
    return prod, created


def record_scraped_url(session: Session, url: str, status: str, status_code: int | None = None) -> None:
    existing = session.get(ScrapedUrl, url)
    if existing is None:
        session.add(ScrapedUrl(url=url, status=status, status_code=status_code, scraped_at=_now()))
    else:
        existing.status = status
        existing.status_code = status_code
        existing.scraped_at = _now()


def is_url_fresh(session: Session, url: str, max_age_hours: int) -> bool:
    row = session.get(ScrapedUrl, url)
    if row is None or row.status != "ok":
        return False
    age = (datetime.now(timezone.utc).replace(tzinfo=None) - row.scraped_at).total_seconds() / 3600.0
    return age < max_age_hours


def get_or_create_category(session: Session, slug: str, name: str | None = None, url: str | None = None) -> Category:
    cat = session.query(Category).filter_by(slug=slug).one_or_none()
    if cat is None:
        cat = Category(slug=slug, name=name or slug, url=url or f"{BASE_URL}/{slug}/")
        session.add(cat)
        session.flush()
    return cat


class TelegramSubscriber(Base):
    __tablename__ = "telegram_subscribers"

    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(String(64), unique=True, nullable=False, index=True)
    username = Column(String(128))
    first_name = Column(String(128))
    min_drop_pct = Column(Integer, default=10)  # only alert if drop >= this %
    digest_mode = Column(Boolean, default=False)  # daily digest instead of instant alerts
    active = Column(Boolean, default=True)
    subscribed_at = Column(DateTime(timezone=True), default=_now)
    last_alert_at = Column(DateTime(timezone=True), nullable=True)


class ProductSubscription(Base):
    """Per-product subscription for Telegram users."""
    __tablename__ = "product_subscriptions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(String(64), nullable=False, index=True)
    sku = Column(String(128), ForeignKey("products.sku"), nullable=False, index=True)
    target_price = Column(Integer, nullable=True)  # alert when price <= this
    min_drop_pct = Column(Integer, nullable=True)  # alert if drop >= this %
    active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=_now)
    last_alert_at = Column(DateTime(timezone=True), nullable=True)

    product = relationship("Product")


class ProductView(Base):
    """Track product views for analytics."""
    __tablename__ = "product_views"

    id = Column(Integer, primary_key=True, autoincrement=True)
    sku = Column(String(128), ForeignKey("products.sku"), nullable=False, index=True)
    chat_id = Column(String(64), nullable=False, index=True)
    viewed_at = Column(DateTime(timezone=True), default=_now)

    product = relationship("Product")


class ScrapeSchedule(Base):
    __tablename__ = "scrape_schedules"

    id = Column(Integer, primary_key=True, autoincrement=True)
    category = Column(String(128), unique=True, nullable=False, index=True)
    enabled = Column(Boolean, default=False)
    interval = Column(String(16), default="daily")  # hourly | daily
    pages = Column(Integer, default=1)
    detail = Column(Boolean, default=False)
    next_run_at = Column(DateTime(timezone=True), nullable=True)
    last_run_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now)


def get_or_create_schedule(session: Session, category: str) -> ScrapeSchedule:
    sched = session.query(ScrapeSchedule).filter_by(category=category).one_or_none()
    if sched is None:
        sched = ScrapeSchedule(category=category)
        session.add(sched)
        session.flush()
    return sched


class PriceHistory(Base):
    __tablename__ = "price_history"

    id = Column(Integer, primary_key=True, autoincrement=True)
    sku = Column(String(128), ForeignKey("products.sku"), nullable=False, index=True)
    price_kes = Column(Integer, nullable=False)
    observed_at = Column(DateTime(timezone=True), default=_now, index=True)

    product = relationship("Product", back_populates="price_history")


def record_price_history(session: Session, sku: str, price_kes: int) -> None:
    """Record a price observation for a product."""
    session.add(PriceHistory(sku=sku, price_kes=price_kes, observed_at=_now()))


class Watchlist(Base):
    """User watchlist items - track specific SKUs with price thresholds."""
    __tablename__ = "watchlist"

    id = Column(Integer, primary_key=True, autoincrement=True)
    sku = Column(String(128), ForeignKey("products.sku"), nullable=False, index=True)
    contact_type = Column(String(32), nullable=False)  # telegram | email | sms
    contact_value = Column(String(256), nullable=False)  # chat_id | email | phone
    target_price = Column(Integer, nullable=True)  # alert when price <= this
    min_drop_pct = Column(Integer, nullable=True)  # alert if drop >= this %
    active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=_now)
    last_alert_at = Column(DateTime(timezone=True), nullable=True)

    product = relationship("Product")


class NotificationPreference(Base):
    """Per-contact notification channel preferences."""
    __tablename__ = "notification_preferences"

    id = Column(Integer, primary_key=True, autoincrement=True)
    contact_type = Column(String(32), nullable=False)  # email | sms
    contact_value = Column(String(256), nullable=False, unique=True, index=True)
    active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=_now)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now)
