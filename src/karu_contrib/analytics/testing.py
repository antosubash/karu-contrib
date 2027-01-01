"""Test assertion helpers for ``karu_contrib.analytics``."""

from __future__ import annotations

from karu_contrib.analytics.buffer import flush as flush_analytics
from karu_contrib.analytics.store import operations_summary, overview_summary, pages_summary

__all__ = [
    "assert_operation_tracked",
    "assert_page_visited",
    "assert_unique_visitors",
    "flush_analytics",
]


async def assert_page_visited(path: str, *, min_views: int = 1, window: str = "24h") -> None:
    """Flush buffered analytics and assert ``path`` has at least ``min_views`` recorded views."""
    await flush_analytics()
    summary = await pages_summary(window)
    for row in summary.top_pages:
        if row.key == path and row.views >= min_views:
            return
    found = {row.key: row.views for row in summary.top_pages}
    raise AssertionError(
        f"Expected page {path!r} to have >= {min_views} views in window {window!r}, found: {found}"
    )


async def assert_unique_visitors(expected: int, *, window: str = "24h") -> None:
    """Flush buffered analytics and assert the unique visitor count equals ``expected``."""
    await flush_analytics()
    summary = await overview_summary(window)
    if summary.unique_visitors != expected:
        raise AssertionError(
            f"Expected {expected} unique visitor(s) in window {window!r}, "
            f"got {summary.unique_visitors}"
        )


async def assert_operation_tracked(
    name: str,
    *,
    category: str = "",
    min_count: int = 1,
    window: str = "24h",
) -> None:
    """Flush buffered analytics and assert an operation ``name`` was recorded."""
    await flush_analytics()
    summary = await operations_summary(window, category=category)
    for row in summary.rows:
        if row.key == name and row.count >= min_count:
            return
    found = [(row.category, row.key, row.count) for row in summary.rows]
    raise AssertionError(
        f"Expected operation {name!r} (category={category!r}) with >= {min_count} count "
        f"in window {window!r}, found: {found}"
    )
