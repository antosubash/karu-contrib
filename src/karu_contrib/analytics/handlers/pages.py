"""Page visits and attribution handler for ``/analytics/pages``."""

from __future__ import annotations

from karu.web import Request, Response

from karu_contrib.analytics.buffer import flush
from karu_contrib.analytics.formats import visit_chart, window_labels
from karu_contrib.analytics.pages import page
from karu_contrib.analytics.store import WINDOWS, pages_summary

__all__ = ["index"]


async def index(request: Request) -> Response:
    """Render page views, unique visitors, referrers, UTM campaigns, and audience breakdowns."""
    await flush()
    raw_window = request.query_params.get("window", "7d").strip().lower()
    active_window = raw_window if raw_window in WINDOWS else "7d"
    summary = await pages_summary(active_window)
    return await page(
        request,
        "pages",
        {
            "summary": summary,
            "chart": visit_chart(summary.series, active_window),
            "windows": window_labels(),
            "active_window": active_window,
        },
        section="pages",
    )
