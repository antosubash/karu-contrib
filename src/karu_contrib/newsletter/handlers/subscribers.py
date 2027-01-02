"""Subscriber management, list assignment, and CSV import/export handlers in Studio."""

from __future__ import annotations

import secrets
from collections import defaultdict

import sqlalchemy as sa
from karu import dates, db, orm
from karu.db import NotFoundError, UniqueViolationError
from karu.i18n import gettext as _
from karu.view import view
from karu.web import Request, Response, redirect

from karu_contrib.newsletter.csv_io import export_subscribers_csv, import_subscribers_csv
from karu_contrib.newsletter.engine import clean_address, hash_token
from karu_contrib.newsletter.lists import (
    add_subscriber_to_lists,
    list_all_lists,
    set_subscriber_lists,
    subscriber_list_ids,
)
from karu_contrib.newsletter.menu import studio_nav
from karu_contrib.newsletter.models import (
    ListMembership,
    NewsletterDelivery,
    NewsletterIssue,
    NewsletterList,
    Subscriber,
)
from karu_contrib.newsletter.segments import normalize_tags, parse_tags_csv
from karu_contrib.newsletter.urls import address, parse_positive_int64

_PER_PAGE = 50


async def _lists_map_for(subscriber_ids: list[int]) -> dict[int, list[str]]:
    if not subscriber_ids:
        return {}
    stmt = (
        sa.select(ListMembership.subscriber_id, NewsletterList.slug)
        .join(NewsletterList, NewsletterList.id == ListMembership.list_id)
        .where(ListMembership.subscriber_id.in_(subscriber_ids))
        .order_by(NewsletterList.sort_order.asc(), NewsletterList.name.asc())
    )
    async with db.session(read_only=True) as session:
        rows = (await session.execute(stmt)).all()
    out: dict[int, list[str]] = defaultdict(list)
    for sub_id, slug in rows:
        out[int(sub_id)].append(str(slug))
    return out


async def _collect_all_tags() -> list[str]:
    async with db.session(read_only=True) as session:
        rows = (await session.scalars(sa.select(Subscriber.tags))).all()
    found: set[str] = set()
    for tag_list in rows:
        for tag in tag_list or ():
            if isinstance(tag, str) and tag.strip():
                found.add(tag.strip().lower())
    return sorted(found)


async def index(request: Request) -> Response:
    """List subscribers with status/list/tag/search filtering and optional CSV export."""
    status_filter = request.query_params.get("status", "").strip()
    list_filter = request.query_params.get("list", "").strip()
    tag_filter = request.query_params.get("tag", "").strip().lower()
    q = request.query_params.get("q", "").strip()
    export_fmt = request.query_params.get("format", "").strip().lower()

    stmt = sa.select(Subscriber)
    if status_filter in ("confirmed", "pending", "unsubscribed", "bounced", "complained"):
        stmt = stmt.where(Subscriber.status == status_filter)
    else:
        status_filter = ""

    selected_list_id: int | None = None
    if list_filter.isdigit():
        selected_list_id = int(list_filter)
        stmt = stmt.join(ListMembership, ListMembership.subscriber_id == Subscriber.id).where(
            ListMembership.list_id == selected_list_id
        )

    if q:
        stmt = stmt.where(
            sa.or_(
                Subscriber.email.icontains(q, autoescape=True),
                Subscriber.name.icontains(q, autoescape=True),
                Subscriber.source.icontains(q, autoescape=True),
            )
        )

    stmt = stmt.order_by(Subscriber.created_at.desc(), Subscriber.id.desc())

    if export_fmt == "csv":
        async with db.session(read_only=True) as session:
            subs = list((await session.scalars(stmt)).all())
        if tag_filter:
            subs = [s for s in subs if tag_filter in {t.lower() for t in (s.tags or ())}]
        list_map = await _lists_map_for([s.id for s in subs])
        body = export_subscribers_csv(subs, list_map)
        return (
            Response(body=body, status=200)
            .with_header("content-type", "text/csv; charset=utf-8")
            .with_header("content-disposition", 'attachment; filename="subscribers.csv"')
        )

    return await _render_list(
        request,
        stmt,
        status_filter=status_filter,
        list_filter=selected_list_id,
        tag_filter=tag_filter,
        q=q,
    )


async def _render_list(
    request: Request,
    stmt: sa.Select[Subscriber],
    *,
    status_filter: str = "",
    list_filter: int | None = None,
    tag_filter: str = "",
    q: str = "",
    error: str = "",
    status: int = 200,
) -> Response:
    async with db.session(read_only=True) as session:
        if tag_filter:
            all_matching = list((await session.scalars(stmt)).all())
            filtered = [
                s for s in all_matching if tag_filter in {t.lower() for t in (s.tags or ())}
            ]
            items = filtered[:_PER_PAGE]
            paged = None
        else:
            page = max(1, request.query_int("page", 1))
            paged = await orm.paginate(session, stmt, page=page, per_page=_PER_PAGE)
            if page > paged.last_page:
                paged = await orm.paginate(session, stmt, page=paged.last_page, per_page=_PER_PAGE)
            items = list(paged.items)
    all_lists = await list_all_lists()
    all_tags = await _collect_all_tags()
    list_map = await _lists_map_for([s.id for s in items])
    return view(
        "newsletter::studio/subscribers_index",
        {
            **studio_nav(request, "subscribers"),
            "subscribers": items,
            "paginator": paged,
            "lists": all_lists,
            "all_tags": all_tags,
            "subscriber_lists": list_map,
            "status_labels": {
                "confirmed": _("Confirmed"),
                "pending": _("Pending"),
                "unsubscribed": _("Unsubscribed"),
                "bounced": _("Bounced"),
                "complained": _("Complained"),
            },
            "status_filter": status_filter,
            "list_filter": list_filter,
            "tag_filter": tag_filter,
            "q": q,
            "error": error,
        },
        status=status,
    )


async def store(request: Request) -> Response:
    """Manually add a confirmed subscriber from the studio."""
    form = await request.form()
    raw_email = str(form.get("email") or "").strip()
    name = str(form.get("name") or "").replace("\x00", "").strip()[:160]
    raw_list_ids = form.getlist("list_ids") if hasattr(form, "getlist") else []
    selected_list_ids = [int(v) for v in raw_list_ids if isinstance(v, str) and v.isdigit()]

    try:
        clean = clean_address(raw_email)
    except ValueError:
        return await _render_list(
            request,
            sa.select(Subscriber).order_by(Subscriber.created_at.desc(), Subscriber.id.desc()),
            error=_("Please enter a valid email address."),
            status=422,
        )

    now = dates.now()
    sub_id: int | None = None
    try:
        async with db.session() as session:
            existing = (
                await session.scalars(sa.select(Subscriber).where(Subscriber.email == clean))
            ).first()
            if existing is None:
                sub = Subscriber(
                    email=clean,
                    name=name,
                    status="confirmed",
                    token_hash=hash_token(secrets.token_urlsafe(32)),
                    confirmed_at=now,
                )
                session.add(sub)
                await session.flush()
                sub_id = sub.id
            else:
                existing.status = "confirmed"
                existing.name = name or existing.name
                existing.confirmed_at = existing.confirmed_at or now
                existing.unsubscribed_at = None
                await session.flush()
                sub_id = existing.id
    except UniqueViolationError:
        pass

    if sub_id is not None and selected_list_ids:
        await add_subscriber_to_lists(sub_id, selected_list_ids)

    request.session.flash("newsletter_notice", _("{email} is subscribed.").format(email=clean))
    return redirect(address("subscribers.index"), status=303)


async def import_csv(request: Request) -> Response:
    """Import subscribers from an uploaded CSV file or pasted CSV text."""
    form = await request.form()
    upload = form.get("csv_file")
    pasted = str(form.get("csv_text") or "").strip()
    raw_list_ids = form.getlist("list_ids") if hasattr(form, "getlist") else []
    selected_list_ids = [int(v) for v in raw_list_ids if isinstance(v, str) and v.isdigit()] or None
    default_status = str(form.get("default_status") or "confirmed").strip().lower()
    if default_status not in ("confirmed", "pending"):
        default_status = "confirmed"

    raw_data: bytes | str = ""
    if upload is not None and not isinstance(upload, str):
        raw_data = await upload.read()
    if not raw_data and pasted:
        raw_data = pasted
    if not raw_data:
        request.session.flash("newsletter_error", _("Please upload a CSV file or paste CSV rows."))
        return redirect(address("subscribers.index"), status=303)

    try:
        report = await import_subscribers_csv(
            raw_data,
            default_status=default_status,
            list_ids=selected_list_ids,
        )
    except ValueError as exc:
        request.session.flash("newsletter_error", str(exc))
        return redirect(address("subscribers.index"), status=303)

    msg = _("Imported {imported}, updated {updated}, skipped {skipped}.").format(
        imported=report.imported,
        updated=report.updated,
        skipped=report.skipped,
    )
    if report.errors:
        request.session.flash("newsletter_error", f"{msg} ({len(report.errors)} error(s))")
    else:
        request.session.flash("newsletter_notice", msg)
    return redirect(address("subscribers.index"), status=303)


async def bulk_action(request: Request) -> Response:
    """Apply a bulk operation (add/remove list, tag, unsubscribe, delete) to selected rows."""
    form = await request.form()
    raw_ids = form.getlist("subscriber_ids") if hasattr(form, "getlist") else []
    sub_ids = [int(v) for v in raw_ids if isinstance(v, str) and v.isdigit()]
    action = str(form.get("bulk_action") or "").strip().lower()
    raw_list_id = str(form.get("bulk_list_id") or "").strip()
    bulk_tag = str(form.get("bulk_tag") or "").strip()

    if not sub_ids:
        request.session.flash("newsletter_error", _("Select at least one subscriber first."))
        return redirect(address("subscribers.index"), status=303)

    if action == "add_to_list" and raw_list_id.isdigit():
        target_list_id = int(raw_list_id)
        for sid in sub_ids:
            await add_subscriber_to_lists(sid, [target_list_id])
        request.session.flash(
            "newsletter_notice",
            _("Added {count} subscriber(s) to list.").format(count=len(sub_ids)),
        )
    elif action == "remove_from_list" and raw_list_id.isdigit():
        target_list_id = int(raw_list_id)
        async with db.session() as session:
            await session.execute(
                sa.delete(ListMembership).where(
                    ListMembership.list_id == target_list_id,
                    ListMembership.subscriber_id.in_(sub_ids),
                )
            )
            await session.flush()
        request.session.flash(
            "newsletter_notice",
            _("Removed {count} subscriber(s) from list.").format(count=len(sub_ids)),
        )
    elif action == "add_tag" and bulk_tag:
        new_tags = parse_tags_csv(bulk_tag)
        async with db.session() as session:
            subs = list(
                (
                    await session.scalars(
                        sa.select(Subscriber).where(Subscriber.id.in_(sub_ids)).with_for_update()
                    )
                ).all()
            )
            for sub in subs:
                sub.tags = normalize_tags([*(sub.tags or ()), *new_tags])
            await session.flush()
        request.session.flash(
            "newsletter_notice",
            _("Tagged {count} subscriber(s).").format(count=len(sub_ids)),
        )
    elif action == "unsubscribe":
        now = dates.now()
        async with db.session() as session:
            await session.execute(
                sa.update(Subscriber)
                .where(Subscriber.id.in_(sub_ids))
                .values(status="unsubscribed", unsubscribed_at=now, token_hash="")
            )
            await session.flush()
        request.session.flash(
            "newsletter_notice",
            _("Unsubscribed {count} subscriber(s).").format(count=len(sub_ids)),
        )
    elif action == "delete":
        async with db.session() as session:
            await session.execute(sa.delete(Subscriber).where(Subscriber.id.in_(sub_ids)))
            await session.flush()
        request.session.flash(
            "newsletter_notice",
            _("Removed {count} subscriber(s).").format(count=len(sub_ids)),
        )
    else:
        request.session.flash("newsletter_error", _("Choose a valid bulk action."))

    return redirect(address("subscribers.index"), status=303)


async def edit(request: Request) -> Response:
    """Edit a subscriber's profile, tags, status, list memberships, and view recent activity."""
    sub_id = parse_positive_int64(request, "subscriber", _("Subscriber not found."))
    async with db.session(read_only=True) as session:
        sub = await session.get(Subscriber, sub_id)
        if sub is None:
            raise NotFoundError(_("Subscriber not found."))
        activity_rows = (
            await session.execute(
                sa.select(NewsletterDelivery, NewsletterIssue.subject)
                .join(NewsletterIssue, NewsletterIssue.id == NewsletterDelivery.issue_id)
                .where(NewsletterDelivery.subscriber_id == sub_id)
                .order_by(NewsletterDelivery.created_at.desc())
                .limit(20)
            )
        ).all()
    all_lists = await list_all_lists()
    member_ids = set(await subscriber_list_ids(sub.id))
    return view(
        "newsletter::studio/subscriber_edit",
        {
            **studio_nav(request, "subscribers"),
            "subscriber": sub,
            "lists": all_lists,
            "member_ids": member_ids,
            "tags_csv": ", ".join(sub.tags or ()),
            "activity": activity_rows,
        },
    )


async def update(request: Request) -> Response:
    """Save changes to a subscriber's name, status, tags, source, and list memberships."""
    sub_id = parse_positive_int64(request, "subscriber", _("Subscriber not found."))
    form = await request.form()
    name = str(form.get("name") or "").replace("\x00", "").strip()[:160]
    status = str(form.get("status") or "").strip().lower()
    tags_csv = str(form.get("tags") or "")
    source = str(form.get("source") or "").replace("\x00", "").strip()[:160]
    raw_list_ids = form.getlist("list_ids") if hasattr(form, "getlist") else []
    selected_list_ids = [int(v) for v in raw_list_ids if isinstance(v, str) and v.isdigit()]

    async with db.session() as session:
        sub = await session.get(Subscriber, sub_id, with_for_update=True)
        if sub is None:
            raise NotFoundError(_("Subscriber not found."))
        sub.name = name
        sub.tags = parse_tags_csv(tags_csv)
        sub.source = source
        if status in ("confirmed", "pending", "unsubscribed", "bounced", "complained"):
            sub.status = status
            if status == "confirmed":
                if sub.confirmed_at is None:
                    sub.confirmed_at = dates.now()
                sub.suppressed_at = None
                sub.suppression_reason = ""
            elif status == "unsubscribed":
                sub.unsubscribed_at = dates.now()
            elif status in ("bounced", "complained") and sub.suppressed_at is None:
                sub.suppressed_at = dates.now()
        await session.flush()

    await set_subscriber_lists(sub_id, selected_list_ids, public_only=False)
    request.session.flash("newsletter_notice", _("Subscriber updated."))
    return redirect(address("subscribers.index"), status=303)


async def confirm_delete(request: Request) -> Response:
    """Show delete confirmation for a subscriber."""
    sub_id = parse_positive_int64(request, "subscriber", _("Subscriber not found."))
    async with db.session(read_only=True) as session:
        sub = await session.get(Subscriber, sub_id)
        if sub is None:
            raise NotFoundError(_("Subscriber not found."))
    return view(
        "newsletter::studio/confirm_delete",
        {
            **studio_nav(request, "subscribers"),
            "heading": _("Remove subscriber"),
            "message": _("Remove {email} from your subscriber list?").format(email=sub.email),
            "delete_action": address("subscribers.destroy", sub.id),
            "cancel_url": address("subscribers.index"),
        },
    )


async def destroy(request: Request) -> Response:
    """Delete a subscriber record."""
    sub_id = parse_positive_int64(request, "subscriber", _("Subscriber not found."))
    async with db.session() as session:
        sub = await session.get(Subscriber, sub_id)
        if sub is None:
            raise NotFoundError(_("Subscriber not found."))
        await session.delete(sub)
        await session.flush()
    request.session.flash("newsletter_notice", _("Subscriber removed."))
    return redirect(address("subscribers.index"), status=303)
