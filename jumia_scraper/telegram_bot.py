"""Telegram bot for price-drop alerts using the raw Bot API.

Features:
- Inline keyboard menu
- Product search via Jumia website
- Per-product subscription management
- Daily digest mode toggle
- Callback query handling for buttons
"""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timezone

import httpx
from bs4 import BeautifulSoup

from .config import (
    BASE_URL,
    USER_AGENT,
    AFFILIATE_TAG,
)
from .db import get_session, TelegramSubscriber, Product, PriceHistory, ProductSubscription
from .notifications import NotificationManager, send_price_drop_alerts as _send_alerts

logger = logging.getLogger("jumia_scraper.telegram")

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
API_BASE = f"https://api.telegram.org/bot{BOT_TOKEN}" if BOT_TOKEN else ""

# Minimum drop % to alert on by default
DEFAULT_MIN_DROP = 10


def _affiliate_url(url: str) -> str:
    """Append affiliate tracking params to a Jumia URL."""
    if not AFFILIATE_TAG:
        return url
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}utm_source=affiliate&utm_medium=telegram&utm_campaign={AFFILIATE_TAG}"


def _api(method: str, **kwargs) -> dict:
    """Call a Telegram Bot API method."""
    if not BOT_TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN not set")
    with httpx.Client(timeout=30.0) as client:
        resp = client.post(f"{API_BASE}/{method}", json=kwargs)
        resp.raise_for_status()
        return resp.json()


def send_message(chat_id: str, text: str, parse_mode: str = "HTML", reply_markup: dict | None = None) -> bool:
    """Send a single message. Returns True on success."""
    try:
        payload: dict = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": parse_mode,
            "disable_web_page_preview": False,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(f"{API_BASE}/sendMessage", json=payload)
            resp.raise_for_status()
            return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to send to %s: %s", chat_id, exc)
        return False


def send_inline_keyboard(chat_id: str, text: str, buttons: list[list[dict]]) -> bool:
    """Send a message with an inline keyboard."""
    markup = {"inline_keyboard": buttons}
    return send_message(chat_id, text, reply_markup=markup)


def answer_callback_query(callback_query_id: str, text: str | None = None) -> bool:
    """Answer a callback query to remove the loading state."""
    try:
        payload: dict = {"callback_query_id": callback_query_id}
        if text is not None:
            payload["text"] = text
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(f"{API_BASE}/answerCallbackQuery", json=payload)
            resp.raise_for_status()
            return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to answer callback: %s", exc)
        return False


# ---------------------------------------------------------------------------
# Keyboard builders
# ---------------------------------------------------------------------------

def main_menu_keyboard() -> list[list[dict]]:
    """Main menu inline keyboard."""
    return [
        [{"text": "🔍 Search Products", "callback_data": "menu_search"}],
        [
            {"text": "📋 My Subscriptions", "callback_data": "menu_my_subs"},
            {"text": "⚙️ Settings", "callback_data": "menu_settings"},
        ],
        [{"text": "ℹ️ Help", "callback_data": "menu_help"}],
    ]


def settings_keyboard() -> list[list[dict]]:
    """Settings inline keyboard."""
    return [
        [
            {"text": "📉 Set Min Drop %", "callback_data": "set_threshold"},
            {"text": "📬 Toggle Digest", "callback_data": "toggle_digest"},
        ],
        [{"text": "🔙 Back to Menu", "callback_data": "menu_main"}],
    ]


def product_subs_keyboard(subs: list[dict]) -> list[list[dict]]:
    """Build keyboard for product subscriptions list."""
    buttons = []
    for sub in subs:
        sku = sub["sku"]
        title = sub.get("title", sku)[:30]
        buttons.append([{"text": f"❌ {title}", "callback_data": f"unsub_{sku}"}])
    buttons.append([{"text": "🔙 Back to Menu", "callback_data": "menu_main"}])
    return buttons


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------

def handle_update(update: dict) -> None:
    """Process a single Telegram update (command, message, or callback query)."""
    # Handle callback queries (inline keyboard buttons)
    cq = update.get("callback_query")
    if cq:
        _handle_callback_query(cq)
        return

    msg = update.get("message") or update.get("edited_message")
    if not msg:
        return
    chat = msg.get("chat", {})
    chat_id = str(chat.get("id"))
    text = (msg.get("text") or "").strip()
    username = msg.get("from", {}).get("username")
    first_name = msg.get("from", {}).get("first_name")

    if text.startswith("/start"):
        _cmd_start(chat_id, username, first_name)
    elif text.startswith("/stop"):
        _cmd_stop(chat_id)
    elif text.startswith("/status"):
        _cmd_status(chat_id)
    elif text.startswith("/threshold"):
        _cmd_threshold(chat_id, text)
    elif text.startswith("/search"):
        _cmd_search(chat_id, text)
    elif text.startswith("/subscribe"):
        _cmd_subscribe(chat_id, text)
    elif text.startswith("/unsubscribe"):
        _cmd_unsubscribe(chat_id, text)
    elif text.startswith("/my_subs"):
        _cmd_my_subs(chat_id)
    elif text.startswith("/digest"):
        _cmd_digest(chat_id)
    elif text.startswith("/help"):
        _cmd_help(chat_id)
    else:
        # Not a command - show main menu
        send_inline_keyboard(
            chat_id,
            "👋 Welcome to Jumia KE Price-Drop Bot!\n\nChoose an option below:",
            main_menu_keyboard(),
        )


def _handle_callback_query(cq: dict) -> None:
    """Handle inline keyboard button callbacks."""
    callback_query_id = cq.get("id")
    chat_id = str(cq.get("from", {}).get("id"))
    data = cq.get("data", "")

    # Always answer the callback to remove loading state
    answer_callback_query(callback_query_id)

    if data == "menu_main":
        send_inline_keyboard(
            chat_id,
            "👋 Main Menu - Choose an option:",
            main_menu_keyboard(),
        )
    elif data == "menu_search":
        send_message(
            chat_id,
            "🔍 Send me a product name to search on Jumia.\n"
            "Example: <code>iPhone 15</code> or <code>Samsung Galaxy</code>\n\n"
            "Or use /search &lt;query&gt;",
        )
    elif data == "menu_my_subs":
        _show_my_subscriptions(chat_id)
    elif data == "menu_settings":
        _show_settings(chat_id)
    elif data == "menu_help":
        _cmd_help(chat_id)
    elif data == "set_threshold":
        send_message(
            chat_id,
            "📉 Send me the minimum drop percentage (1-90).\n"
            "Example: <code>/threshold 20</code>",
        )
    elif data == "toggle_digest":
        _toggle_digest(chat_id)
    elif data.startswith("unsub_"):
        sku = data[len("unsub_"):]
        _unsubscribe_product(chat_id, sku)
    elif data.startswith("sub_"):
        sku = data[len("sub_"):]
        _subscribe_product(chat_id, sku)
    else:
        logger.warning("Unknown callback data: %s", data)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def _cmd_start(chat_id, username, first_name):
    session = get_session()
    try:
        sub = session.query(TelegramSubscriber).filter_by(chat_id=chat_id).one_or_none()
        if sub is None:
            sub = TelegramSubscriber(
                chat_id=chat_id,
                username=username,
                first_name=first_name,
                min_drop_pct=DEFAULT_MIN_DROP,
                active=True,
            )
            session.add(sub)
        else:
            sub.active = True
            sub.username = username or sub.username
            sub.first_name = first_name or sub.first_name
        session.commit()
    finally:
        session.close()

    send_inline_keyboard(
        chat_id,
        f"✅ <b>Subscribed to Jumia KE price-drop alerts!</b>\n\n"
        f"You'll receive alerts when products drop by at least {DEFAULT_MIN_DROP}%.\n\n"
        f"Choose an option below:",
        main_menu_keyboard(),
    )


def _cmd_stop(chat_id):
    session = get_session()
    try:
        sub = session.query(TelegramSubscriber).filter_by(chat_id=chat_id).one_or_none()
        if sub:
            sub.active = False
            session.commit()
    finally:
        session.close()
    send_message(chat_id, "🔕 Unsubscribed. Send /start to re-subscribe.")


def _cmd_status(chat_id):
    session = get_session()
    try:
        sub = session.query(TelegramSubscriber).filter_by(chat_id=chat_id).one_or_none()
        if not sub:
            send_message(chat_id, "You're not subscribed. Send /start to subscribe.")
            return
        status = "Active ✅" if sub.active else "Inactive 🔕"
        digest_status = "On 📬" if sub.digest_mode else "Off ⚡"
        msg = (
            f"<b>Your subscription</b>\n"
            f"Status: {status}\n"
            f"Min drop threshold: {sub.min_drop_pct}%\n"
            f"Daily digest: {digest_status}\n"
            f"Subscribed: {sub.subscribed_at}\n"
            f"Last alert: {sub.last_alert_at or 'Never'}"
        )
        send_inline_keyboard(chat_id, msg, settings_keyboard())
    finally:
        session.close()


def _cmd_threshold(chat_id, text):
    parts = text.split()
    if len(parts) < 2:
        send_message(
            chat_id,
            "Usage: <code>/threshold &lt;percentage&gt;</code>\n"
            "Example: <code>/threshold 20</code>",
        )
        return
    try:
        pct = int(parts[1])
    except ValueError:
        send_message(chat_id, "Please provide a valid number. Example: /threshold 20")
        return
    if pct < 1 or pct > 90:
        send_message(chat_id, "Threshold must be between 1 and 90.")
        return

    session = get_session()
    try:
        sub = session.query(TelegramSubscriber).filter_by(chat_id=chat_id).one_or_none()
        if not sub:
            send_message(chat_id, "You're not subscribed. Send /start first.")
            return
        sub.min_drop_pct = pct
        session.commit()
    finally:
        session.close()
    send_message(chat_id, f"✅ Minimum drop threshold set to {pct}%.")


def _cmd_search(chat_id, text):
    """Search Jumia for products."""
    parts = text.split(None, 1)
    if len(parts) < 2 or not parts[1].strip():
        send_message(
            chat_id,
            "🔍 Usage: <code>/search &lt;product name&gt;</code>\n"
            "Example: <code>/search iPhone 15</code>",
        )
        return
    query = parts[1].strip()
    send_message(chat_id, f"🔍 Searching Jumia for '<b>{query}</b>'...")
    try:
        results = search_jumia(query, limit=5)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Search error: %s", exc)
        send_message(chat_id, "❌ Search failed. Please try again later.")
        return

    if not results:
        send_message(chat_id, f"No results found for '<b>{query}</b>'.")
        return

    msg = f"🔍 Results for '<b>{query}</b>':\n\n"
    buttons = []
    for r in results:
        sku = r["sku"]
        title = r["title"][:40]
        price = r.get("price_kes")
        price_str = f"KSh {price:,}" if price else "Price N/A"
        msg += f"• <b>{title}</b> — {price_str}\n"
        buttons.append([{"text": f"➕ Watch {title}", "callback_data": f"sub_{sku}"}])
    buttons.append([{"text": "🔙 Back to Menu", "callback_data": "menu_main"}])
    send_inline_keyboard(chat_id, msg, buttons)


def _cmd_subscribe(chat_id, text):
    """Subscribe to a specific product by SKU."""
    parts = text.split()
    if len(parts) < 2:
        send_message(
            chat_id,
            "Usage: <code>/subscribe &lt;SKU&gt;</code>\n"
            "Example: <code>/subscribe 328773018</code>\n"
            "Use /search to find products.",
        )
        return
    sku = parts[1].strip()
    _subscribe_product(chat_id, sku)


def _subscribe_product(chat_id: str, sku: str):
    """Subscribe to a specific product."""
    session = get_session()
    try:
        # Verify product exists
        p = session.get(Product, sku)
        if not p:
            send_message(chat_id, f"❌ Product <code>{sku}</code> not found.")
            return

        # Check if already subscribed
        existing = (
            session.query(ProductSubscription)
            .filter_by(chat_id=chat_id, sku=sku, active=True)
            .one_or_none()
        )
        if existing:
            send_message(chat_id, f"✅ Already subscribed to <b>{p.title[:50]}</b>.")
            return

        sub = ProductSubscription(
            chat_id=chat_id,
            sku=sku,
            active=True,
        )
        session.add(sub)
        session.commit()
        send_message(
            chat_id,
            f"✅ Subscribed to <b>{p.title[:60]}</b> (SKU: {sku}).\n"
            f"You'll be alerted when its price drops.",
        )
    finally:
        session.close()


def _cmd_unsubscribe(chat_id, text):
    """Unsubscribe from a specific product."""
    parts = text.split()
    if len(parts) < 2:
        send_message(
            chat_id,
            "Usage: <code>/unsubscribe &lt;SKU&gt;</code>\n"
            "Example: <code>/unsubscribe 328773018</code>\n"
            "Use /my_subs to see your subscriptions.",
        )
        return
    sku = parts[1].strip()
    _unsubscribe_product(chat_id, sku)


def _unsubscribe_product(chat_id: str, sku: str):
    """Unsubscribe from a specific product."""
    session = get_session()
    try:
        w = session.query(ProductSubscription).filter_by(chat_id=chat_id, sku=sku, active=True).first()
        if w:
            w.active = False
            session.commit()
            p = session.get(Product, sku)
            title = p.title[:50] if p else sku
            send_message(chat_id, f"❌ Unsubscribed from <b>{title}</b>.")
        else:
            send_message(chat_id, f"Not subscribed to <code>{sku}</code>.")
    finally:
        session.close()


def _cmd_my_subs(chat_id):
    """List user's product subscriptions."""
    _show_my_subscriptions(chat_id)


def _show_my_subscriptions(chat_id: str):
    session = get_session()
    try:
        subs = (
            session.query(ProductSubscription)
            .filter_by(chat_id=chat_id, active=True)
            .all()
        )
        if not subs:
            send_inline_keyboard(
                chat_id,
                "📋 You have no product subscriptions.\n\n"
                "Use /search &lt;product&gt; to find and subscribe to products.",
                main_menu_keyboard(),
            )
            return

        rows = []
        for s in subs:
            p = session.get(Product, s.sku)
            title = p.title[:35] if p else s.sku
            price = f"KSh {p.price_kes:,}" if p and p.price_kes else "N/A"
            rows.append({"sku": s.sku, "title": title, "price": price})

        msg = "📋 <b>Your Product Subscriptions</b>\n\n"
        for r in rows:
            msg += f"• <b>{r['title']}</b> — {r['price']}\n"
        msg += "\nTap a product below to unsubscribe:"

        send_inline_keyboard(chat_id, msg, product_subs_keyboard(rows))
    finally:
        session.close()


def _cmd_digest(chat_id):
    """Toggle daily digest mode."""
    _toggle_digest(chat_id)


def _toggle_digest(chat_id: str):
    session = get_session()
    try:
        sub = session.query(TelegramSubscriber).filter_by(chat_id=chat_id).one_or_none()
        if not sub:
            send_message(chat_id, "You're not subscribed. Send /start first.")
            return
        sub.digest_mode = not sub.digest_mode
        session.commit()
        status = "On 📬" if sub.digest_mode else "Off ⚡"
        send_message(
            chat_id,
            f"✅ Daily digest mode is now {status}.\n"
            f"{'You will receive a daily summary instead of instant alerts.' if sub.digest_mode else 'You will receive instant alerts.'}",
        )
    finally:
        session.close()


def _cmd_help(chat_id):
    send_message(
        chat_id,
        "<b>Jumia KE Price-Drop Bot</b>\n\n"
        "/start — Subscribe to price-drop alerts\n"
        "/stop — Unsubscribe from all alerts\n"
        "/status — Show your subscription settings\n"
        "/threshold &lt;pct&gt; — Set minimum drop % (default 10)\n"
        "/search &lt;query&gt; — Search Jumia for products\n"
        "/subscribe &lt;SKU&gt; — Subscribe to a specific product\n"
        "/unsubscribe &lt;SKU&gt; — Unsubscribe from a product\n"
        "/my_subs — List your product subscriptions\n"
        "/digest — Toggle daily digest mode\n"
        "/help — Show this message",
    )


# ---------------------------------------------------------------------------
# Jumia search
# ---------------------------------------------------------------------------

def search_jumia(query: str, limit: int = 5) -> list[dict]:
    """Search Jumia Kenya for products and return basic info."""
    search_url = f"{BASE_URL}/catalog/?q={requests_quote(query)}"
    headers = {"User-Agent": USER_AGENT, "Accept-Language": "en-KE,en;q=0.9"}
    with httpx.Client(timeout=30.0, follow_redirects=True) as client:
        resp = client.get(search_url, headers=headers)
        resp.raise_for_status()
        html = resp.text

    soup = BeautifulSoup(html, "html.parser")
    results = []
    for art in soup.select("article.c-prd")[:limit]:
        a = art.select_one("a.core")
        if not a or not a.get("href"):
            continue
        href = a["href"]
        sku = href.rstrip("/").rsplit("-", 1)[-1].replace(".html", "")
        title_el = art.select_one("h3.name")
        title = title_el.get_text(strip=True) if title_el else "Unknown"
        price_el = art.select_one("div.prc")
        price = None
        if price_el:
            digits = re.sub(r"[^\d]", "", price_el.get_text())
            price = int(digits) if digits else None
        results.append({
            "sku": sku,
            "title": title,
            "price_kes": price,
            "url": f"{BASE_URL}{href}",
        })
    return results


def requests_quote(s: str) -> str:
    """Simple URL quote without importing urllib."""
    return s.replace(" ", "+")


# ---------------------------------------------------------------------------
# Alert formatting
# ---------------------------------------------------------------------------

def _format_drop_alert_real(product: Product, current_price: int, hist_min: int, drop_pct: int) -> str:
    """Format a price-drop alert using real historical data."""
    url = _affiliate_url(product.url)
    return (
        f"📉 <b>Price Drop (Verified)</b>\n\n"
        f"<b>{product.title}</b>\n"
        f"💰 Now: KSh {current_price:,}\n"
        f"📊 Lowest seen before: KSh {hist_min:,}\n"
        f"📉 Drop: {drop_pct}%\n"
        f"⭐ Rating: {product.rating or 'N/A'} ({product.review_count} reviews)\n\n"
        f"🛒 <a href=\"{url}\">Buy on Jumia</a>"
    )


def _format_watchlist_alert(product: Product, current_price: int, target_price: int, drop_pct: int) -> str:
    """Format a watchlist alert message."""
    url = _affiliate_url(product.url)
    return (
        f"🎯 <b>Watchlist Alert</b>\n\n"
        f"<b>{product.title}</b>\n"
        f"💰 Now: KSh {current_price:,}\n"
        f"🎯 Your target: KSh {target_price:,}\n"
        f"📉 Drop: {drop_pct}%\n\n"
        f"🛒 <a href=\"{url}\">Buy on Jumia</a>"
    )


def send_price_drop_alerts(min_drop_override: int | None = None, max_alerts: int = 50) -> int:
    """Send price-drop and watchlist alerts via all configured channels.

    Delegates to notifications.send_price_drop_alerts which handles
    Telegram, Email, and SMS channels, plus watchlist threshold checks.

    Args:
        min_drop_override: Force a minimum drop % for all subscribers.
        max_alerts: Maximum number of alerts per channel per run.

    Returns the number of alerts sent.
    """
    if not BOT_TOKEN:
        logger.warning("TELEGRAM_BOT_TOKEN not set; skipping alerts")
        return 0
    notifier = NotificationManager(BOT_TOKEN)
    return _send_alerts(notifier, min_drop_override=min_drop_override, max_alerts=max_alerts)


def run_bot_polling() -> None:
    """Run the bot in polling mode (blocks). Use for --telegram-bot."""
    if not BOT_TOKEN:
        raise RuntimeError("Set TELEGRAM_BOT_TOKEN env var")
    logger.info("Starting Telegram bot polling...")
    offset = 0
    while True:
        offset = poll_updates(offset)


def subscriber_count() -> int:
    session = get_session()
    try:
        return session.query(TelegramSubscriber).filter_by(active=True).count()
    finally:
        session.close()


def product_subscription_count(chat_id: str) -> int:
    """Count active product subscriptions for a chat."""
    session = get_session()
    try:
        return (
            session.query(ProductSubscription)
            .filter_by(chat_id=chat_id, active=True)
            .count()
        )
    finally:
        session.close()
