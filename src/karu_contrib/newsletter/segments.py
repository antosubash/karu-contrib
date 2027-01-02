"""Tag normalization and audience segment filtering for ``karu_contrib.newsletter``."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import timedelta

import sqlalchemy as sa
from karu import dates
from sqlalchemy.ext.asyncio import AsyncSession

from karu_contrib.newsletter.models import ListMembership, NewsletterDelivery, Subscriber

__all__ = [
    "SEGMENT_CHOICES",
    "filter_subscribers_for_issue",
    "normalize_tags",
    "parse_tags_csv",
]

SEGMENT_CHOICES: tuple[tuple[str, str], ...] = (
    ("all", "Everyone in audience"),
    ("joined_30d", "Joined in the last 30 days"),
    ("never_opened", "Never opened a previous issue"),
)


def normalize_tags(tags: Iterable[str]) -> list[str]:
    """Return deduplicated, lowercase, trimmed tag names (max 32 tags, 40 chars each)."""
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in tags:
        tag = " ".join(str(raw).replace("\x00", "").strip().lower().split())[:40]
        if tag and tag not in seen:
            seen.add(tag)
            cleaned.append(tag)
            if len(cleaned) >= 32:
                break
    return cleaned


def parse_tags_csv(raw: str) -> list[str]:
    """Parse a comma-separated string of tags into normalized tag names."""
    if not raw:
        return []
    return normalize_tags(part for part in raw.split(","))


async def filter_subscribers_for_issue(
    session: AsyncSession,
    *,
    list_id: int | None,
    segment_filter: str = "all",
) -> list[Subscriber]:
    """Return confirmed subscribers matching ``list_id`` and ``segment_filter``."""
    stmt = sa.select(Subscriber).where(Subscriber.status == "confirmed")
    if list_id is not None:
        stmt = stmt.join(ListMembership, ListMembership.subscriber_id == Subscriber.id).where(
            ListMembership.list_id == list_id
        )
    segment = (segment_filter or "all").strip()
    if segment == "joined_30d":
        cutoff = dates.now() - timedelta(days=30)
        stmt = stmt.where(
            sa.or_(
                Subscriber.confirmed_at >= cutoff,
                sa.and_(Subscriber.confirmed_at.is_(None), Subscriber.created_at >= cutoff),
            )
        )
    elif segment == "never_opened":
        opened_subq = sa.select(NewsletterDelivery.subscriber_id).where(
            NewsletterDelivery.opened_at.is_not(None)
        )
        stmt = stmt.where(Subscriber.id.not_in(opened_subq))

    stmt = stmt.order_by(Subscriber.id)
    subscribers = list((await session.scalars(stmt)).all())

    if segment.startswith("tag:"):
        target_tag = segment[4:].strip().lower()
        if target_tag:
            subscribers = [
                sub
                for sub in subscribers
                if target_tag in {str(t).lower() for t in (sub.tags or ())}
            ]

    return subscribers
