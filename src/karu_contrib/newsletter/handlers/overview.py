"""Overview dashboard handler for the Newsletter Studio."""

from __future__ import annotations

import sqlalchemy as sa
from karu import db
from karu.view import view
from karu.web import Request, Response

from karu_contrib.newsletter.lists import list_all_lists, list_subscriber_counts
from karu_contrib.newsletter.menu import studio_nav
from karu_contrib.newsletter.models import NewsletterIssue, Subscriber


async def index(request: Request) -> Response:
    """Show subscriber totals, recent issues, engagement averages, and lists."""
    async with db.session(read_only=True) as session:
        status_rows = (
            await session.execute(
                sa.select(Subscriber.status, sa.func.count(Subscriber.id)).group_by(
                    Subscriber.status
                )
            )
        ).all()
        sub_counts = {str(s): int(c) for s, c in status_rows}
        recent_issues = list(
            (
                await session.scalars(
                    sa.select(NewsletterIssue).order_by(NewsletterIssue.updated_at.desc()).limit(6)
                )
            ).all()
        )
        sent_totals = (
            await session.execute(
                sa.select(
                    sa.func.count(NewsletterIssue.id),
                    sa.func.coalesce(sa.func.sum(NewsletterIssue.sent_count), 0),
                    sa.func.coalesce(sa.func.sum(NewsletterIssue.unique_open_count), 0),
                    sa.func.coalesce(sa.func.sum(NewsletterIssue.unique_click_count), 0),
                ).where(NewsletterIssue.status == "sent")
            )
        ).one()

    sent_issues_count = int(sent_totals[0] or 0)
    total_delivered = int(sent_totals[1] or 0)
    total_unique_opens = int(sent_totals[2] or 0)
    total_unique_clicks = int(sent_totals[3] or 0)
    avg_open_rate = (
        round((total_unique_opens / total_delivered) * 100.0, 1) if total_delivered else 0.0
    )
    avg_click_rate = (
        round((total_unique_clicks / total_delivered) * 100.0, 1) if total_delivered else 0.0
    )

    lists = await list_all_lists()
    list_counts = await list_subscriber_counts()

    return view(
        "newsletter::studio/overview",
        {
            **studio_nav(request, "overview"),
            "confirmed_count": sub_counts.get("confirmed", 0),
            "pending_count": sub_counts.get("pending", 0),
            "unsubscribed_count": sub_counts.get("unsubscribed", 0),
            "sent_issues_count": sent_issues_count,
            "avg_open_rate": avg_open_rate,
            "avg_click_rate": avg_click_rate,
            "recent_issues": recent_issues,
            "lists": lists,
            "list_counts": list_counts,
        },
    )
