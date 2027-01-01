"""Operational analytics handler for ``/analytics/operations``."""

from __future__ import annotations

from karu.i18n import gettext as _
from karu.web import Request, Response

from karu_contrib.analytics.buffer import flush
from karu_contrib.analytics.formats import operation_chart, window_labels, word
from karu_contrib.analytics.pages import page, route_url
from karu_contrib.analytics.store import WINDOWS, OperationsSummary, operations_summary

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
            "category_links": _category_links(summary),
            "chart": operation_chart(summary.series, active_window),
            "windows": window_labels(),
            "active_window": active_window,
        },
        section="operations",
    )


def _category_links(summary: OperationsSummary) -> list[tuple[str, str, bool]]:
    """Return the kinds to choose from: the address, the name and whether it is the open one."""

    def address(**kept: str) -> str:
        return route_url("operations.index", window=summary.window, **kept)

    links = [(address(), _("All"), not summary.active_category)]
    names = [total.category for total in summary.categories]
    if summary.active_category and summary.active_category not in names:
        names.append(summary.active_category)
    for name in names:
        links.append((address(category=name), word(name), name == summary.active_category))
    return links
