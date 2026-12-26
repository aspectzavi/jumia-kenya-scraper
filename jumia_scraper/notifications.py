"""Multi-channel notification system for price-drop alerts.

Supports Telegram, Email (SMTP), and SMS (Africa's Talking / Twilio).
"""
from __future__ import annotations

import logging
import smtplib
import ssl
from datetime import datetime, timezone, timedelta
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import Protocol

import httpx

from .config import (
    AFRICASTALKING_API_KEY,
    AFRICASTALKING_SENDER_ID,
    AFRICASTALKING_USERNAME,
    AFFILIATE_TAG,
    SMTP_FROM,
    SMTP_HOST,
    SMTP_PASS,
    SMTP_PORT,
    SMTP_USE_TLS,
    SMTP_USER,
    TWILIO_ACCOUNT_SID,
    TWILIO_AUTH_TOKEN,
    TWILIO_FROM_NUMBER,
)
from .db import (
    get_session,
    Product,
    PriceHistory,
    TelegramSubscriber,
    Watchlist,
    ProductSubscription,
)

logger = logging.getLogger("jumia_scraper.notifications")


class NotificationChannel(Protocol):
    """Abstract notification channel."""

    name: str

    def send(self, recipient: str, subject: str, body: str, html_body: str | None = None) -> bool:
        """Send a notification. Returns True on success."""
        ...


class TelegramChannel:
    """Send messages via Telegram Bot API."""

    name = "telegram"

    def __init__(self, bot_token: str):
        self.bot_token = bot_token
        self.api_base = f"https://api.telegram.org/bot{bot_token}"

    def send(self, recipient: str, subject: str, body: str, html_body: str | None = None) -> bool:
        text = html_body or body
        try:
            with httpx.Client(timeout=30.0) as client:
                resp = client.post(
                    f"{self.api_base}/sendMessage",
                    json={
                        "chat_id": recipient,
                        "text": text,
                        "parse_mode": "HTML",
                        "disable_web_page_preview": False,
                    },
                )
                resp.raise_for_status()
                return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("Telegram send failed to %s: %s", recipient, exc)
            return False


class EmailChannel:
    """Send emails via SMTP."""

    name = "email"

    def __init__(self):
        self.enabled = bool(SMTP_HOST and SMTP_USER and SMTP_PASS)

    def send(self, recipient: str, subject: str, body: str, html_body: str | None = None) -> bool:
        if not self.enabled:
            logger.warning("Email not configured; skipping %s", recipient)
            return False
        try:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = subject
            msg["From"] = SMTP_FROM
            msg["To"] = recipient

            msg.attach(MIMEText(body, "plain"))
            if html_body:
                msg.attach(MIMEText(html_body, "html"))

            context = ssl.create_default_context()
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30) as server:
                if SMTP_USE_TLS:
                    server.starttls(context=context)
                if SMTP_USER and SMTP_PASS:
                    server.login(SMTP_USER, SMTP_PASS)
                server.send_message(msg)
                return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("Email send failed to %s: %s", recipient, exc)
            return False


class SMSChannel:
    """Send SMS via Africa's Talking (primary) or Twilio (fallback)."""

    name = "sms"

    def __init__(self):
        self.at_username = AFRICASTALKING_USERNAME
        self.at_api_key = AFRICASTALKING_API_KEY
        self.at_sender = AFRICASTALKING_SENDER_ID
        self.twilio_sid = TWILIO_ACCOUNT_SID
        self.twilio_token = TWILIO_AUTH_TOKEN
        self.twilio_from = TWILIO_FROM_NUMBER
        self.enabled = bool(
            (self.at_username and self.at_api_key)
            or (self.twilio_sid and self.twilio_token and self.twilio_from)
        )

    def send(self, recipient: str, subject: str, body: str, html_body: str | None = None) -> bool:
        if not self.enabled:
            logger.warning("SMS not configured; skipping %s", recipient)
            return False
        # SMS body should be short
        sms_body = body[:160]
        if html_body:
            # Strip HTML tags for SMS
            import re

            sms_body = re.sub(r"<[^>]+>", "", html_body)[:160]

        # Try Africa's Talking first
        if self.at_username and self.at_api_key:
            try:
                with httpx.Client(timeout=30.0) as client:
                    resp = client.post(
                        "https://api.africastalking.com/version1/messaging",
                        data={
                            "username": self.at_username,
                            "to": recipient,
                            "message": sms_body,
                            "from": self.at_sender,
                        },
                        headers={
                            "Accept": "application/json",
                            "apiKey": self.at_api_key,
                        },
                    )
                    resp.raise_for_status()
                    return True
            except Exception as exc:  # noqa: BLE001
                logger.warning("Africa's Talking SMS failed to %s: %s", recipient, exc)

        # Fallback to Twilio
        if self.twilio_sid and self.twilio_token and self.twilio_from:
            try:
                with httpx.Client(timeout=30.0) as client:
                    resp = client.post(
                        f"https://api.twilio.com/2010-04-01/Accounts/{self.twilio_sid}/Messages.json",
                        data={
                            "To": recipient,
                            "From": self.twilio_from,
                            "Body": sms_body,
                        },
                        auth=(self.twilio_sid, self.twilio_token),
                    )
                    resp.raise_for_status()
                    return True
            except Exception as exc:  # noqa: BLE001
                logger.warning("Twilio SMS failed to %s: %s", recipient, exc)

        return False


class NotificationManager:
    """Manage multiple notification channels and route messages."""

    def __init__(self, bot_token: str):
        self.channels: dict[str, NotificationChannel] = {}
        self.channels["telegram"] = TelegramChannel(bot_token)
        self.channels["email"] = EmailChannel()
        self.channels["sms"] = SMSChannel()

    def send(self, contact_type: str, contact_value: str, subject: str, body: str, html_body: str | None = None) -> bool:
        """Send a notification via the specified channel."""
        channel = self.channels.get(contact_type)
        if not channel:
            logger.warning("Unknown channel: %s", contact_type)
            return False
        return channel.send(contact_value, subject, body, html_body)

    def send_all(self, contact_type: str, contact_value: str, subject: str, body: str, html_body: str | None = None) -> bool:
        """Send via all enabled channels for backward compatibility."""
        success = False
        for channel in self.channels.values():
            if channel.send(contact_value, subject, body, html_body):
                success = True
        return success


def format_alert(
    product_title: str,
    current_price: int,
    hist_min: int | None,
    drop_pct: int,
    product_url: str,
    affiliate_tag: str | None = None,
) -> tuple[str, str]:
    """Format alert subject and body (plain + HTML)."""
    sep = "&" if "?" in product_url else "?"
    tracked_url = f"{product_url}{sep}utm_source=alert&utm_medium=notify&utm_campaign={affiliate_tag or 'watchlist'}"

    if hist_min:
        subject = f"📉 Price Drop: {product_title}"
        body = (
            f"Price Drop Alert!\n\n"
            f"{product_title}\n"
            f"Now: KSh {current_price:,}\n"
            f"Lowest before: KSh {hist_min:,}\n"
            f"Drop: {drop_pct}%\n\n"
            f"Buy: {tracked_url}"
        )
        html_body = (
            f"<b>📉 Price Drop (Verified)</b>\n\n"
            f"<b>{product_title}</b>\n"
            f"💰 Now: KSh {current_price:,}\n"
            f"📊 Lowest before: KSh {hist_min:,}\n"
            f"📉 Drop: {drop_pct}%\n\n"
            f"🛒 <a href=\"{tracked_url}\">Buy on Jumia</a>"
        )
    else:
        subject = f"🎯 Watchlist Alert: {product_title}"
        body = (
            f"Watchlist Alert!\n\n"
            f"{product_title}\n"
            f"Now: KSh {current_price:,}\n"
            f"Target: KSh {hist_min or 'N/A':,}\n\n"
            f"Buy: {tracked_url}"
        )
        html_body = (
            f"<b>🎯 Watchlist Alert</b>\n\n"
            f"<b>{product_title}</b>\n"
            f"💰 Now: KSh {current_price:,}\n"
            f"🎯 Target: KSh {hist_min or 'N/A':,}\n\n"
            f"🛒 <a href=\"{tracked_url}\">Buy on Jumia</a>"
        )

    return subject, body, html_body


def send_price_drop_alerts(
    notifier: NotificationManager,
    min_drop_override: int | None = None,
    max_alerts: int = 50,
) -> int:
    """Send price-drop alerts via all enabled channels.

    Checks two conditions:
    1. Genuine price drops: current price < historical minimum (from price_history)
    2. Watchlist items: current price <= target_price or drop >= min_drop_pct

    Args:
        notifier: NotificationManager instance
        min_drop_override: Force a minimum drop % for all subscribers
        max_alerts: Maximum alerts per channel per run

    Returns total alerts sent.
    """
    import time

    session = get_session()
    try:
        subscribers = session.query(TelegramSubscriber).filter_by(active=True).all()
        watchlist_items = session.query(Watchlist).filter_by(active=True).all()

        if not subscribers and not watchlist_items:
            return 0

        # Build product price lookup: sku -> (current_price, hist_min, title, url)
        from .db import Product

        products = session.query(Product).all()
        product_map = {p.sku: p for p in products}

        # Compute genuine price drops
        drop_candidates: list[tuple[int, str, int, int]] = []  # (drop_pct, sku, current, hist_min)
        for sku, p in product_map.items():
            hist = [h.price_kes for h in p.price_history] if p.price_history else []
            if not hist:
                continue
            hist_min = min(hist)
            current = p.price_kes or 0
            if current < hist_min:
                drop_pct = round((1 - current / hist_min) * 100)
                drop_candidates.append((drop_pct, sku, current, hist_min))

        drop_candidates.sort(key=lambda x: x[0], reverse=True)
        top_drops = drop_candidates[:max_alerts]

        sent = 0

        # Alert Telegram subscribers about genuine drops
        if subscribers and top_drops:
            for sub in subscribers:
                threshold = min_drop_override or sub.min_drop_pct or DEFAULT_MIN_DROP
                for drop_pct, sku, current_price, hist_min in top_drops:
                    if drop_pct < threshold:
                        continue
                    p = product_map.get(sku)
                    if not p:
                        continue
                    subject, body, html_body = format_alert(
                        p.title, current_price, hist_min, drop_pct, p.url, AFFILIATE_TAG
                    )
                    if notifier.send("telegram", sub.chat_id, subject, body, html_body):
                        sent += 1
                        time.sleep(0.4)
                sub.last_alert_at = datetime.now(timezone.utc).replace(tzinfo=None)

        # Alert watchlist item owners
        for wl in watchlist_items:
            p = product_map.get(wl.sku)
            if not p or not p.price_kes:
                continue

            current_price = p.price_kes
            hist = [h.price_kes for h in p.price_history] if p.price_history else []
            hist_min = min(hist) if hist else None

            should_alert = False
            drop_pct = 0

            # Check target price
            if wl.target_price and current_price <= wl.target_price:
                should_alert = True
                drop_pct = round((1 - current_price / wl.target_price) * 100) if wl.target_price else 0

            # Check min drop % from historical min
            elif wl.min_drop_pct and hist_min and current_price < hist_min:
                drop_pct = round((1 - current_price / hist_min) * 100)
                if drop_pct >= wl.min_drop_pct:
                    should_alert = True

            if not should_alert:
                continue

            # Avoid spamming - check if we alerted recently
            if wl.last_alert_at:
                from datetime import timedelta

                if (datetime.now(timezone.utc).replace(tzinfo=None) - wl.last_alert_at).total_seconds() < 3600:
                    continue  # Don't alert more than once per hour per watchlist item

            effective_hist_min = wl.target_price or hist_min
            subject, body, html_body = format_alert(
                p.title, current_price, effective_hist_min, drop_pct, p.url, AFFILIATE_TAG
            )
            if notifier.send(wl.contact_type, wl.contact_value, subject, body, html_body):
                sent += 1
                wl.last_alert_at = datetime.now(timezone.utc).replace(tzinfo=None)
                time.sleep(0.4)

        session.commit()
        return sent
    finally:
        session.close()
