"""Schedule management and background scheduler for recurring scrapes."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone, timedelta

logger = logging.getLogger("jumia_scraper")

_INTERVALS = {
    "hourly": timedelta(hours=1),
    "daily": timedelta(days=1),
}


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ScheduleManager:
    """In-process background scheduler driven by ScrapeSchedule rows in the DB."""

    def __init__(self, session_factory, pipeline_run):
        self.session_factory = session_factory
        self.pipeline_run = pipeline_run
        self._lock = threading.Lock()
        self._threads: dict[str, threading.Thread] = {}
        self._stop: dict[str, threading.Event] = {}
        self._running = False

    def start(self):
        """Start scheduler threads for all enabled schedules."""
        with self._lock:
            if self._running:
                return
            self._running = True
        session = self.session_factory()
        try:
            from .db import ScrapeSchedule

            scheds = session.query(ScrapeSchedule).filter_by(enabled=True).all()
            for s in scheds:
                self._start_thread(s.category, s.interval, s.pages, s.detail)
        finally:
            session.close()

    def _start_thread(self, category, interval, pages, detail):
        if category in self._threads:
            return
        stop = threading.Event()
        self._stop[category] = stop

        def loop():
            from .config import ScrapeSettings

            while not stop.is_set():
                session = self.session_factory()
                try:
                    from .db import ScrapeSchedule, ScrapeRun

                    s = (
                        session.query(ScrapeSchedule)
                        .filter_by(category=category, enabled=True)
                        .one_or_none()
                    )
                    if s is None:
                        break  # schedule disabled/removed

                    now = _now()
                    next_run = s.next_run_at or now
                    if now < next_run:
                        # wait until next run, checking stop every 10s
                        slept = 0
                        while slept < (next_run - now).total_seconds() and not stop.is_set():
                            time.sleep(min(10, (next_run - now).total_seconds() - slept))
                            slept += 10
                        if stop.is_set():
                            break
                    # run the scrape
                    try:
                        settings = ScrapeSettings(
                            categories=[category], pages=s.pages, detail=s.detail
                        )
                        totals = self.pipeline_run(settings, progress=logger.info, resume=True)
                        s.last_run_at = now
                        s.next_run_at = now + _INTERVALS[s.interval]
                        session.commit()
                        logger.info(
                            "Scheduled scrape %s done: %s", category, totals
                        )
                        # Send auto-alerts for new price drops after scheduled scrape
                        try:
                            from .telegram_bot import send_price_drop_alerts
                            sent = send_price_drop_alerts()
                            if sent:
                                logger.info(
                                    "Scheduled scrape %s sent %s price-drop alerts", category, sent
                            )
                        except Exception as alert_exc:
                            logger.warning("Scheduled scrape %s alert failed: %s", category, alert_exc)
                    except Exception as exc:  # keep loop alive
                        logger.exception("Scheduled scrape %s failed: %s", category, exc)
                finally:
                    session.close()

        t = threading.Thread(target=loop, daemon=True, name=f"sched-{category}")
        self._threads[category] = t
        t.start()

    def enable(self, category, interval="daily", pages=1, detail=False):
        session = self.session_factory()
        try:
            from .db import ScrapeSchedule

            s = session.query(ScrapeSchedule).filter_by(category=category).one_or_none()
            if s is None:
                s = ScrapeSchedule(
                    category=category,
                    enabled=True,
                    interval=interval,
                    pages=pages,
                    detail=detail,
                    next_run_at=_now(),
                )
                session.add(s)
            else:
                s.enabled = True
                s.interval = interval
                s.pages = pages
                s.detail = detail
                s.next_run_at = _now()
            session.commit()
        finally:
            session.close()
        self._start_thread(category, interval, pages, detail)

    def disable(self, category):
        session = self.session_factory()
        try:
            from .db import ScrapeSchedule

            s = session.query(ScrapeSchedule).filter_by(category=category).one_or_none()
            if s:
                s.enabled = False
                session.commit()
        finally:
            session.close()
        stop = self._stop.get(category)
        if stop:
            stop.set()
        t = self._threads.pop(category, None)
        # thread will exit on its next loop iteration

    def list_schedules(self):
        session = self.session_factory()
        try:
            from .db import ScrapeSchedule

            return session.query(ScrapeSchedule).order_by(ScrapeSchedule.category).all()
        finally:
            session.close()

    def get(self, category):
        session = self.session_factory()
        try:
            from .db import ScrapeSchedule

            return session.query(ScrapeSchedule).filter_by(category=category).one_or_none()
        finally:
            session.close()
