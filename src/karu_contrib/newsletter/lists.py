"""Audience / topic list management for ``karu_contrib.newsletter``."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from karu import db, services_of
from karu.db import UniqueViolationError

from karu_contrib.newsletter.models import ListMembership, NewsletterList, Subscriber
from karu_contrib.newsletter.settings import Settings

__all__ = [
    "default_list_ids",
    "ensure_configured_lists",
    "list_all_lists",
    "list_public_lists",
    "list_subscriber_counts",
    "resolve_list_ids",
    "set_subscriber_lists",
    "subscriber_list_ids",
]


async def ensure_configured_lists() -> list[NewsletterList]:
    """Ensure every declarative ``ListConfig`` on ``NewsletterPackage`` exists in the database."""
    settings = services_of(Settings)
    if not settings.lists:
        return []
    created_or_existing: list[NewsletterList] = []
    for order, cfg in enumerate(settings.lists):
        try:
            async with db.session() as session:
                existing = (
                    await session.scalars(
                        sa.select(NewsletterList).where(NewsletterList.slug == cfg.slug)
                    )
                ).first()
                if existing is None:
                    existing = NewsletterList(
                        slug=cfg.slug,
                        name=cfg.name,
                        description=cfg.description,
                        is_default=cfg.is_default,
                        is_public=cfg.is_public,
                        sort_order=order,
                        from_name=cfg.from_name,
                        from_email=cfg.from_email,
                        reply_to=cfg.reply_to,
                        welcome_subject=cfg.welcome_subject,
                        welcome_markdown=cfg.welcome_markdown,
                    )
                    session.add(existing)
                    await session.flush()
                created_or_existing.append(existing)
        except UniqueViolationError:
            async with db.session(read_only=True) as session:
                existing = (
                    await session.scalars(
                        sa.select(NewsletterList).where(NewsletterList.slug == cfg.slug)
                    )
                ).one()
                created_or_existing.append(existing)
    return created_or_existing


async def list_all_lists() -> list[NewsletterList]:
    """Return all newsletter lists ordered by ``sort_order`` then ``name``."""
    await ensure_configured_lists()
    async with db.session(read_only=True) as session:
        return list(
            (
                await session.scalars(
                    sa.select(NewsletterList).order_by(
                        NewsletterList.sort_order.asc(), NewsletterList.name.asc()
                    )
                )
            ).all()
        )


async def list_public_lists() -> list[NewsletterList]:
    """Return all publicly selectable newsletter lists."""
    await ensure_configured_lists()
    async with db.session(read_only=True) as session:
        return list(
            (
                await session.scalars(
                    sa.select(NewsletterList)
                    .where(NewsletterList.is_public.is_(True))
                    .order_by(NewsletterList.sort_order.asc(), NewsletterList.name.asc())
                )
            ).all()
        )


async def default_list_ids() -> list[int]:
    """Return IDs of lists marked ``is_default=True``."""
    await ensure_configured_lists()
    async with db.session(read_only=True) as session:
        return list(
            (
                await session.scalars(
                    sa.select(NewsletterList.id).where(NewsletterList.is_default.is_(True))
                )
            ).all()
        )


async def resolve_list_ids(
    slugs: Sequence[str] | None = None,
    *,
    public_only: bool = False,
) -> list[int]:
    """Resolve list slugs to IDs, falling back to default lists when ``slugs`` is ``None``."""
    await ensure_configured_lists()
    if slugs is None:
        return await default_list_ids()
    clean = [s.strip().lower() for s in slugs if s and s.strip()]
    if not clean:
        return []
    stmt = sa.select(NewsletterList.id).where(NewsletterList.slug.in_(clean))
    if public_only:
        stmt = stmt.where(NewsletterList.is_public.is_(True))
    async with db.session(read_only=True) as session:
        return list((await session.scalars(stmt)).all())


async def subscriber_list_ids(subscriber_id: int) -> list[int]:
    """Return the list IDs currently joined by ``subscriber_id``."""
    async with db.session(read_only=True) as session:
        return list(
            (
                await session.scalars(
                    sa.select(ListMembership.list_id).where(
                        ListMembership.subscriber_id == subscriber_id
                    )
                )
            ).all()
        )


async def set_subscriber_lists(
    subscriber_id: int,
    list_ids: Sequence[int],
    *,
    public_only: bool = False,
) -> list[int]:
    """Replace a subscriber's list memberships (optionally restricting changes to public lists)."""
    target_set = set(list_ids)
    async with db.session() as session:
        if public_only:
            allowed_ids = set(
                (
                    await session.scalars(
                        sa.select(NewsletterList.id).where(NewsletterList.is_public.is_(True))
                    )
                ).all()
            )
            target_set &= allowed_ids
            existing_rows = list(
                (
                    await session.scalars(
                        sa.select(ListMembership).where(
                            ListMembership.subscriber_id == subscriber_id,
                            ListMembership.list_id.in_(allowed_ids) if allowed_ids else sa.false(),
                        )
                    )
                ).all()
            )
        else:
            valid_ids = set((await session.scalars(sa.select(NewsletterList.id))).all())
            target_set &= valid_ids
            existing_rows = list(
                (
                    await session.scalars(
                        sa.select(ListMembership).where(
                            ListMembership.subscriber_id == subscriber_id
                        )
                    )
                ).all()
            )

        existing_ids = {row.list_id for row in existing_rows}
        for row in existing_rows:
            if row.list_id not in target_set:
                await session.delete(row)
        for lid in sorted(target_set - existing_ids):
            session.add(ListMembership(list_id=lid, subscriber_id=subscriber_id))
        await session.flush()

        final = list(
            (
                await session.scalars(
                    sa.select(ListMembership.list_id).where(
                        ListMembership.subscriber_id == subscriber_id
                    )
                )
            ).all()
        )
    return final


async def add_subscriber_to_lists(subscriber_id: int, list_ids: Sequence[int]) -> None:
    """Idempotently add ``subscriber_id`` to each list in ``list_ids``."""
    if not list_ids:
        return
    async with db.session() as session:
        existing = set(
            (
                await session.scalars(
                    sa.select(ListMembership.list_id).where(
                        ListMembership.subscriber_id == subscriber_id,
                        ListMembership.list_id.in_(list(list_ids)),
                    )
                )
            ).all()
        )
        for lid in dict.fromkeys(list_ids):
            if lid not in existing:
                session.add(ListMembership(list_id=lid, subscriber_id=subscriber_id))
        await session.flush()


async def list_subscriber_counts() -> dict[int, int]:
    """Return ``{list_id: confirmed_subscriber_count}`` for all lists."""
    stmt = (
        sa.select(
            ListMembership.list_id,
            sa.func.count(sa.distinct(ListMembership.subscriber_id)),
        )
        .join(Subscriber, Subscriber.id == ListMembership.subscriber_id)
        .where(Subscriber.status == "confirmed")
        .group_by(ListMembership.list_id)
    )
    async with db.session(read_only=True) as session:
        rows = (await session.execute(stmt)).all()
    return {int(lid): int(cnt) for lid, cnt in rows}
