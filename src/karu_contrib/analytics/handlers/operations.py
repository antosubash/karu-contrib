"""Operational analytics handler for ``/analytics/operations``."""

from __future__ import annotations

from karu.web import Request, Response

from karu_contrib.analytics.buffer import flush
from karu_contrib.analytics.pages import page
from karu_contrib.analytics.store import WINDOWS, operations_summary

__all__ = ["index"]


async def index(request: Request) -> Response:
    """Render operational analytics with optional category filtering."""
    await flush()
    raw_window = request.query_params.get("window", "7d").strip().lower()
    active_window = raw_window if raw_window in WINDOWS else "7d"
    category = request.query_params.get("category", "").strip().lower()
    summary = await operations_summary(active_window, category=category)
    return await page(
        request,
        "operations",
        {
            "summary": summary,
            "windows": tuple(WINDOWS.keys()),
            "active_window": active_window,
        },
        section="operations",
    )
