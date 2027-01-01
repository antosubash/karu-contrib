"""What the monitor's pages call a status, and the chart of its requests."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from karu.i18n import format_datetime, format_decimal, format_time
from karu.i18n import gettext as _

from karu_contrib._frame import figures
from karu_contrib.monitor.aggregates import WindowSummary

__all__ = ["chart_of", "number_formats", "word"]

_WEEK = "7d"


def number_formats() -> dict[str, Callable[..., str]]:
    """Return the functions that the templates write numbers, times and statuses with."""
    return {**figures.number_formats(), "word": word}


def word(stored: str) -> str:
    """Translate a status or a tag. What has no word, such as 404 or the name of a route, stays."""
    words = {
        "ok": _("ok"),
        "failed": _("failed"),
        "error": _("error"),
        "client-error": _("not accepted"),
        "exception": _("exception"),
        "critical": _("critical"),
        "warning": _("warning"),
        "skipped": _("skipped"),
        "cancelled": _("cancelled"),
        "slow": _("slow"),
        "n+1": _("repeated"),
        "write": _("write"),
        "hit": _("hit"),
        "miss": _("miss"),
        "forget": _("forget"),
        "replica": _("replica"),
    }
    return words.get(stored, stored)


def chart_of(summary: WindowSummary) -> figures.Chart:
    """Return the chart of a summary."""

    def time_of(bucket: int) -> str:
        when = datetime.fromtimestamp(bucket, UTC)
        if summary.window == _WEEK:
            return format_datetime(when, "EEE HH:mm")
        return format_time(when, "short")

    return figures.chart_of(
        [
            figures.Point(
                time=time_of(point.bucket),
                text=_(
                    "{time}: {requests} requests, {errors} errors",
                    time=time_of(point.bucket),
                    requests=format_decimal(point.requests),
                    errors=format_decimal(point.errors),
                ),
                count=point.requests,
                part=point.errors,
            )
            for point in summary.series
        ]
    )
