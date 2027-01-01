"""How the pages write numbers, and the bars of a chart."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime

from karu.i18n import format_datetime, format_decimal, format_percent
from karu.i18n import gettext as _

__all__ = ["Bar", "Chart", "Point", "chart_of", "duration", "moment", "number_formats", "percent"]


@dataclass(frozen=True, slots=True)
class Point:
    """What was counted in one part of the time. ``part`` is how many of ``count`` stand out."""

    time: str
    text: str
    count: int
    part: int


@dataclass(frozen=True, slots=True)
class Bar:
    """One bar of a chart, with its heights in percent of the highest."""

    text: str
    height: float
    part_height: float


@dataclass(frozen=True, slots=True)
class Chart:
    """The bars of a chart. ``most`` names the highest, and is empty if nothing was counted."""

    bars: list[Bar]
    axis: list[str]
    most: str


def number_formats() -> dict[str, Callable[..., str]]:
    """Return the functions that the templates write numbers and times with."""
    return {
        "duration": duration,
        "moment": moment,
        "number": format_decimal,
        "percent": percent,
    }


def duration(milliseconds: float | None) -> str:
    """Write a duration with the unit that keeps it short, or nothing for None."""
    if milliseconds is None:
        return ""
    if milliseconds >= 1000:
        return _("{n} s", n=format_decimal(round(milliseconds / 1000, 1)))
    digits = 2 if milliseconds < 1 else 1 if milliseconds < 10 else None
    return _("{n} ms", n=format_decimal(round(milliseconds, digits)))


def percent(value: float) -> str:
    """Write a percentage that is stored as one, such as 0.4."""
    return format_percent(value / 100, "#,##0.##%")


def moment(when: datetime) -> str:
    """Write when something happened, with the seconds."""
    return format_datetime(when, "medium")


def chart_of(points: Sequence[Point]) -> Chart:
    """Return the chart of what was counted over time."""
    highest = max(points, key=lambda point: point.count, default=None)
    peak = highest.count if highest else 0

    def height(count: int) -> float:
        # A bar that stands for something is never too low to see.
        return max(round(count / peak * 100, 1), 2) if count else 0

    return Chart(
        bars=[Bar(point.text, height(point.count), height(point.part)) for point in points],
        axis=[points[at].time for at in (0, len(points) // 2, -1)] if points else [],
        most=_("Most at {time}: {n}", time=highest.time, n=format_decimal(peak))
        if highest and peak
        else "",
    )
