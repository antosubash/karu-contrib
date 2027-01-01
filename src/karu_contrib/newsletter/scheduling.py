"""Scheduled newsletter issue dispatch runner (multi-node safe)."""

from __future__ import annotations

from dataclasses import dataclass

import sqlalchemy as sa
from karu import dates, db

from karu_contrib.newsletter.engine import dispatch_issue
from karu_contrib.newsletter.models import NewsletterIssue

__all__ = ["ScheduleReport", "run_scheduled_issues"]


@dataclass(frozen=True, slots=True)
class ScheduleReport:
    """Summary returned by ``run_scheduled_issues``."""

    dispatched: int
    issue_ids: tuple[int, ...]


async def run_scheduled_issues() -> ScheduleReport:
    """Dispatch all ``scheduled`` newsletter issues whose ``scheduled_at <= now``.

    Each issue is claimed atomically by ``dispatch_issue``, so concurrent runners cannot
    double-send an issue.
    """
    now = dates.now()
    async with db.session(read_only=True) as session:
        due_ids = list(
            (
                await session.scalars(
                    sa.select(NewsletterIssue.id)
                    .where(
                        NewsletterIssue.status == "scheduled",
                        NewsletterIssue.scheduled_at.is_not(None),
                        NewsletterIssue.scheduled_at <= now,
                    )
                    .order_by(NewsletterIssue.scheduled_at.asc(), NewsletterIssue.id.asc())
                )
            ).all()
        )

    dispatched_ids: list[int] = []
    for issue_id in due_ids:
        try:
            await dispatch_issue(issue_id)
        except (LookupError, ValueError):
            # Already claimed by another worker or reverted to draft/sent meanwhile.
            continue
        dispatched_ids.append(issue_id)

    return ScheduleReport(dispatched=len(dispatched_ids), issue_ids=tuple(dispatched_ids))
