"""What the pages call a kind of operation or a device, and their charts."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from karu.i18n import format_date, format_decimal, format_time
from karu.i18n import gettext as _

from karu_contrib._frame import figures
from karu_contrib.analytics.store import TrendPoint

__all__ = ["measured", "number_formats", "operation_chart", "visit_chart", "window_labels", "word"]


def number_formats() -> dict[str, Callable[..., str]]:
    """Return the functions that the templates write numbers, times and kinds with."""
    return {**figures.number_formats(), "measured": measured, "word": word}


def measured(category: str, value: float) -> str:
    """Write what an operation measured: a time, or a number for AI tokens and your own events."""
    if category == "auth":
        return ""
    return format_decimal(value) if category in ("ai", "custom") else figures.duration(value)


def word(stored: str) -> str:
    """Translate a kind or a device. What has no word, such as the name of a page, stays."""
    words = {
        "http": _("Requests"),
        "job": _("Jobs"),
        "schedule": _("Scheduled tasks"),
        "workflow": _("Workflows"),
        "auth": _("Sign-ins"),
        "ai": _("AI"),
        "custom": _("Your events"),
        "Desktop": _("Desktop"),
        "Mobile": _("Mobile"),
        "Tablet": _("Tablet"),
        "Other": _("Other"),
    }
    return words.get(stored, stored)


def window_labels() -> list[tuple[str, str]]:
    """Return the windows with what people read for each."""
    return [
        ("24h", _("24 hours")),
        ("7d", _("7 days")),
        ("30d", _("30 days")),
        ("90d", _("90 days")),
    ]


def visit_chart(series: list[TrendPoint], window: str) -> figures.Chart:
    """Return the chart of page views, with the visitors as their part."""
    return _chart(
        series,
        window,
        lambda time, point: _(
            "{time}: {views} page views, {visitors} visitors",
            time=time,
            views=format_decimal(point.primary),
            visitors=format_decimal(point.secondary),
        ),
    )


def operation_chart(series: list[TrendPoint], window: str) -> figures.Chart:
    """Return the chart of operations, with the ones that failed as their part."""
    return _chart(
        series,
        window,
        lambda time, point: _(
            "{time}: {operations} operations, {failed} failed",
            time=time,
            operations=format_decimal(point.primary),
            failed=format_decimal(point.secondary),
        ),
    )


def _chart(
    series: list[TrendPoint], window: str, text: Callable[[str, TrendPoint], str]
) -> figures.Chart:
    points = []
    for point in series:
        when = datetime.fromtimestamp(point.bucket, UTC)
        # A day is counted in UTC, so its date must not move to the time zone of the reader.
        time = format_time(when, "short") if window == "24h" else format_date(when.date(), "medium")
        points.append(figures.Point(time, text(time, point), point.primary, point.secondary))
    return figures.chart_of(points)
