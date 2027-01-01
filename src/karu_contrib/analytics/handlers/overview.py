"""Overview dashboard handler for ``/analytics``."""

from __future__ import annotations

from karu.web import Request, Response

from karu_contrib.analytics.buffer import flush
from karu_contrib.analytics.pages import page
from karu_contrib.analytics.store import WINDOWS, overview_summary

__all__ = ["index"]


async def index(request: Request) -> Response:
    """Render the combined page-visit and operations overview dashboard."""
    await flush()
    raw_window = request.query_params.get("window", "7d").strip().lower()
    active_window = raw_window if raw_window in WINDOWS else "7d"
    summary = await overview_summary(active_window)
    return await page(
        request,
        "overview",
        {
            "summary": summary,
            "windows": tuple(WINDOWS.keys()),
            "active_window": active_window,
        },
        section="overview",
    )
