"""Console commands for ``karu_contrib.analytics``."""

from __future__ import annotations

import click
from karu import require_app
from karu.console import ConsoleContext

from karu_contrib.analytics.buffer import flush, recording_paused
from karu_contrib.analytics.settings import ANALYTICS_RETENTION_DAYS
from karu_contrib.analytics.store import clear_all, overview_summary, prune_before

__all__ = ["ClearCommand", "PruneCommand", "SummaryCommand"]


class PruneCommand:
    """Delete analytics rollups and daily uniques older than the retention window."""

    name = "analytics:prune"
    description = "Delete analytics rollups older than the configured retention period."
    params = (
        click.Option(
            ["--days"],
            type=click.IntRange(1),
            default=None,
            help="Override retention window in days (defaults to analytics.retention_days).",
        ),
    )

    async def handle(self, ctx: ConsoleContext) -> int:
        raw_days = ctx.params.get("days")
        with recording_paused():
            days = (
                int(raw_days)
                if raw_days is not None
                else int(await require_app("karu_analytics").settings.get(ANALYTICS_RETENTION_DAYS))
            )

        removed = await prune_before(days)
        ctx.info(f"Pruned {removed} analytics row(s) older than {days} day(s).")
        return 0


class ClearCommand:
    """Delete all stored analytics rollups and daily uniques."""

    name = "analytics:clear"
    description = "Delete all stored analytics data."

    async def handle(self, ctx: ConsoleContext) -> int:
        await flush()
        removed = await clear_all()
        ctx.info(f"Cleared {removed} analytics row(s).")
        return 0


class SummaryCommand:
    """Print a quick CLI summary of page visits and operations for a time window."""

    name = "analytics:summary"
    description = "Show a summary of page visits and operational analytics."
    params = (
        click.Option(
            ["--window"],
            type=str,
            default="7d",
            help="Time window: 24h, 7d, 30d, or 90d.",
        ),
    )

    async def handle(self, ctx: ConsoleContext) -> int:
        await flush()
        window = str(ctx.params.get("window") or "7d").strip().lower()
        summary = await overview_summary(window)
        ctx.info(f"Analytics summary ({summary.window})")
        ctx.info(
            f"  Page views: {summary.page_views} | "
            f"Unique visitors: {summary.unique_visitors} | "
            f"Active users: {summary.active_users} | "
            f"Avg page latency: {summary.avg_page_ms:.1f} ms"
        )
        ctx.info(
            f"  Operations: {summary.total_operations} | "
            f"Errors: {summary.operation_errors} ({summary.operation_error_rate_pct:.1f}%)"
        )
        return 0
