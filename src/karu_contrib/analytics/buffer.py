"""Bounded per-App in-memory event buffer and public ``track()`` / ``flush()`` API."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
from collections import deque
from collections.abc import Generator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from karu import dates, services_of

from karu_contrib.analytics.privacy import sanitize_text

__all__ = [
    "AnalyticsBuffer",
    "OperationEvent",
    "PageVisitEvent",
    "flush",
    "is_paused",
    "recording_paused",
    "track",
]

_paused: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "karu_analytics_paused", default=False
)


@contextlib.contextmanager
def recording_paused() -> Generator[None]:
    """Suppress analytics capture inside the current async context (used during flushes/reads)."""
    token = _paused.set(True)
    try:
        yield
    finally:
        _paused.reset(token)


def is_paused() -> bool:
    """Return True if analytics recording is currently paused in this async context."""
    return _paused.get()


@dataclass(frozen=True, slots=True)
class PageVisitEvent:
    """One captured page visit waiting in the per-App buffer."""

    occurred_at: datetime
    path: str
    route: str
    visitor_hash: str
    duration_ms: float
    referrer: str = ""
    utm_source: str = ""
    utm_medium: str = ""
    utm_campaign: str = ""
    device: str = "Desktop"
    browser: str = "Other"
    os_name: str = "Other"
    locale: str = ""
    user_hash: str = ""


@dataclass(frozen=True, slots=True)
class OperationEvent:
    """One captured operational or custom business event waiting in the per-App buffer."""

    occurred_at: datetime
    category: str
    name: str
    is_error: bool = False
    value: float = 0.0
    user_hash: str = ""


class AnalyticsBuffer:
    """Bounded per-App in-memory buffer flushed periodically to the database."""

    __slots__ = ("_dropped", "_lock", "_max_size", "_operations", "_pages")

    def __init__(self, *, max_size: int = 2000) -> None:
        self._max_size = max(100, max_size)
        self._pages: deque[PageVisitEvent] = deque()
        self._operations: deque[OperationEvent] = deque()
        self._dropped: int = 0
        self._lock = asyncio.Lock()

    @property
    def dropped(self) -> int:
        """Number of events dropped because the buffer reached ``max_size``."""
        return self._dropped

    @property
    def pending_count(self) -> int:
        """Total number of buffered page and operation events awaiting flush."""
        return len(self._pages) + len(self._operations)

    def enqueue_page(self, event: PageVisitEvent) -> bool:
        """Append a page visit event without blocking; drops if buffer is full."""
        if len(self._pages) >= self._max_size:
            self._dropped += 1
            return False
        self._pages.append(event)
        return True

    def enqueue_operation(self, event: OperationEvent) -> bool:
        """Append an operation event without blocking; drops if buffer is full."""
        if len(self._operations) >= self._max_size:
            self._dropped += 1
            return False
        self._operations.append(event)
        return True

    def drain(self) -> tuple[list[PageVisitEvent], list[OperationEvent]]:
        """Atomically drain and return all currently buffered events."""
        pages = list(self._pages)
        self._pages.clear()
        operations = list(self._operations)
        self._operations.clear()
        return pages, operations

    async def flush(self) -> int:
        """Flush all buffered events to the database. Returns total events written."""
        from karu_contrib.analytics.store import record_batch

        async with self._lock:
            pages, operations = self.drain()
            if not pages and not operations:
                return 0
            with recording_paused():
                await record_batch(pages, operations)
            return len(pages) + len(operations)


async def track(
    name: str,
    *,
    category: str = "custom",
    value: float = 0.0,
    is_error: bool = False,
    occurred_at: datetime | None = None,
) -> bool:
    """Record a custom operational or business event (e.g. ``await track("checkout.completed")``).

    Returns ``True`` if queued into the active App's buffer, or ``False`` if analytics is
    disabled, paused, or saturated.
    """
    if is_paused():
        return False
    clean_name = sanitize_text(name, max_bytes=500)
    clean_cat = sanitize_text(category, max_bytes=32).lower() or "custom"
    if not clean_name:
        raise ValueError("analytics.track() requires a non-empty event name.")
    if clean_cat == "total":
        raise ValueError("analytics.track() category 'total' is reserved.")
    from karu import require_app

    from karu_contrib.analytics.settings import (
        ANALYTICS_RECORDING,
        ANALYTICS_TRACK_OPERATIONS,
        AnalyticsConfig,
    )

    try:
        cfg = services_of(AnalyticsConfig)
        buf = services_of(AnalyticsBuffer)
    except LookupError:
        return False
    if not cfg.enabled:
        return False
    try:
        with recording_paused():
            settings_mgr = require_app("karu_analytics").settings
            if not bool(await settings_mgr.get(ANALYTICS_RECORDING)):
                return False
            if not bool(await settings_mgr.get(ANALYTICS_TRACK_OPERATIONS)):
                return False
    except Exception:
        return False
    event = OperationEvent(
        occurred_at=occurred_at or dates.now(),
        category=clean_cat,
        name=clean_name,
        is_error=bool(is_error),
        value=float(value),
    )
    return buf.enqueue_operation(event)


async def flush() -> int:
    """Flush the active App's analytics buffer immediately (useful in tests and CLI commands)."""
    try:
        buf: Any = services_of(AnalyticsBuffer)
    except LookupError:
        return 0
    return int(await buf.flush())
