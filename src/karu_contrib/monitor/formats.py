"""How the pages write numbers, and the bars of the chart."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from karu.i18n import format_datetime, format_decimal, format_percent, format_time
from karu.i18n import gettext as _

from karu_contrib.monitor.aggregates import WindowSummary

__all__ = ["Bar", "Chart", "chart_of", "duration", "moment", "number_formats", "percent", "word"]

_WEEK = "7d"


@dataclass(frozen=True, slots=True)
class Bar:
    """The requests of one part of the time."""

    text: str
    height: float
    error_height: float


@dataclass(frozen=True, slots=True)
class Chart:
    """The requests over time. ``peak`` is the most that one bar has."""

    bars: list[Bar]
    axis: list[str]
    peak: int
    peak_time: str


def number_formats() -> dict[str, Callable[..., str]]:
    """Return the functions that the templates write numbers and times with."""
    return {
        "duration": duration,
        "moment": moment,
        "number": format_decimal,
        "percent": percent,
        "word": word,
    }


def duration(milliseconds: float | None) -> str:
    """Write a duration with the unit that keeps it short, or nothing for None."""
    if milliseconds is None:
        return ""
    if milliseconds >= 1000:
        return _("{n} s", n=format_decimal(round(milliseconds / 1000, 1)))
    digits = 2 if milliseconds < 1 else 1 if milliseconds < 10 else None
    return _("{n} ms", n=format_decimal(round(milliseconds, digits)))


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


def percent(value: float) -> str:
    """Write a percentage that is stored as one, such as 0.4."""
    return format_percent(value / 100, "#,##0.##%")


def moment(when: datetime) -> str:
    """Write when something happened, with the seconds."""
    return format_datetime(when, "medium")


def chart_of(summary: WindowSummary) -> Chart:
    """Return the chart of a summary."""
    series = summary.series
    peak = max((point.requests for point in series), default=0)
    highest = next((point for point in series if point.requests == peak), None)

    def time_of(bucket: int) -> str:
        when = datetime.fromtimestamp(bucket, UTC)
        if summary.window == _WEEK:
            return format_datetime(when, "EEE HH:mm")
        return format_time(when, "short")

    def height(count: int) -> float:
        # A bar that stands for something is never too low to see.
        return max(round(count / peak * 100, 1), 2) if count else 0

    return Chart(
        bars=[
            Bar(
                text=_(
                    "{time}: {requests} requests, {errors} errors",
                    time=time_of(point.bucket),
                    requests=format_decimal(point.requests),
                    errors=format_decimal(point.errors),
                ),
                height=height(point.requests),
                error_height=height(point.errors),
            )
            for point in series
        ],
        axis=[time_of(series[at].bucket) for at in (0, len(series) // 2, -1)] if series else [],
        peak=peak,
        peak_time=time_of(highest.bucket) if highest else "",
    )
