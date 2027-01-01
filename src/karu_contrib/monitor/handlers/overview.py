"""Overview dashboard handler for ``/monitor`` (Pulse-style health + recent activity)."""

from __future__ import annotations

from karu.i18n import gettext as _
from karu.web import Request, Response

from karu_contrib.monitor.aggregates import WINDOWS, window_summary
from karu_contrib.monitor.formats import chart_of
from karu_contrib.monitor.pages import page
from karu_contrib.monitor.store import overview_stats, tags_for_entries


def _window_labels() -> list[tuple[str, str]]:
    """Return the windows with what people read for each."""
    return [
        ("1h", _("1 hour")),
        ("6h", _("6 hours")),
        ("24h", _("24 hours")),
        ("7d", _("7 days")),
    ]


async def index(request: Request) -> Response:
    """Render the monitor overview with time-windowed aggregates and recent activity."""
    raw_window = request.query_params.get("window", "1h").strip().lower()
    active_window = raw_window if raw_window in WINDOWS else "1h"
    summary = await window_summary(active_window)
    stats = await overview_stats()
    return await page(
        request,
        "overview",
        {
            "stats": stats,
            "query_tags": await tags_for_entries([e.id for e in stats.recent_slow_queries]),
            "summary": summary,
            "chart": chart_of(summary),
            "windows": _window_labels(),
            "active_window": active_window,
        },
        section="overview",
    )
