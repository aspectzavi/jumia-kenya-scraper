"""HTTP client with throttling, retries, and robots-friendly behavior."""
from __future__ import annotations

import threading
import time
from typing import Optional

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

from ..config import (
    USER_AGENT,
    REQUEST_TIMEOUT,
    REQUESTS_PER_SECOND,
    MAX_RETRIES,
    MAX_CONCURRENT_DETAILS,
)


class RateLimiter:
    def __init__(self, rps: float):
        self.min_interval = 1.0 / rps if rps > 0 else 0.0
        self._lock = threading.Lock()
        self._last = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            elapsed = now - self._last
            if elapsed < self.min_interval:
                time.sleep(self.min_interval - elapsed)
            self._last = time.monotonic()


_limiter = RateLimiter(REQUESTS_PER_SECOND)


class HttpClient:
    def __init__(self, max_connections: int = MAX_CONCURRENT_DETAILS):
        self.client = httpx.Client(
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en-KE,en;q=0.9"},
            timeout=REQUEST_TIMEOUT,
            follow_redirects=True,
            http2=False,
            limits=httpx.Limits(
                max_keepalive_connections=max_connections,
                max_connections=max_connections * 2,
            ),
        )

    def close(self) -> None:
        self.client.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @retry(
        stop=stop_after_attempt(MAX_RETRIES),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        retry=retry_if_exception_type((httpx.TransportError, httpx.HTTPStatusError)),
        reraise=True,
    )
    def get(self, url: str) -> httpx.Response:
        _limiter.wait()
        resp = self.client.get(url)
        if resp.status_code in (429, 500, 502, 503, 504):
            resp.raise_for_status()
        resp.raise_for_status()
        return resp
