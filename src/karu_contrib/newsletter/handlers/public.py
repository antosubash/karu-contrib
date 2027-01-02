"""Public newsletter handlers: signup, confirm, unsubscribe, preferences, archive, tracking."""

from __future__ import annotations

from functools import partial

import sqlalchemy as sa
from karu import db, orm, services_of
from karu.db import NotFoundError
from karu.i18n import gettext as _
from karu.view import view
from karu.web import Request, Response, abort, redirect

from karu_contrib.newsletter.engine import (
    clean_address,
    confirm_subscriber,
    subscribe,
    unsubscribe_subscriber,
    unsubscribe_url,
    update_subscriber_preferences,
    verify_preferences_subscriber,
)
from karu_contrib.newsletter.issue_mail import render_issue_html
from karu_contrib.newsletter.lists import list_public_lists, subscriber_list_ids
from karu_contrib.newsletter.models import NewsletterIssue, NewsletterList, Subscriber
from karu_contrib.newsletter.public_pages import dead_link, public_context, status_page
from karu_contrib.newsletter.settings import Settings
from karu_contrib.newsletter.tracking import (
    PIXEL_GIF,
    record_click,
    record_open,
    verify_click_token,
    verify_open_token,
)
from karu_contrib.newsletter.urls import comes_from_this_site, lookup_slug, parse_positive_int64


async def store_subscribe(request: Request) -> Response:
    """Handle public newsletter signup with honeypot, origin check, and anti-enumeration."""
    if not comes_from_this_site(request):
        abort(403, _("Cross-site newsletter submissions are not allowed."))

    form = await request.form()
    honeypot = str(form.get("website") or "").strip()
    if honeypot:
        return await _check_your_inbox(request)

    raw_email = str(form.get("email") or "").strip()
    name = str(form.get("name") or "").strip()
    source = str(
        form.get("source")
        or form.get("utm_source")
        or request.query_params.get("utm_source", "")
        or request.query_params.get("source", "")
        or ""
    ).strip()[:160]
    raw_lists = form.getlist("lists") if hasattr(form, "getlist") else []
    list_slugs: list[str] | None = None
    if raw_lists:
        slugs: list[str] = []
        for item in raw_lists:
            for part in str(item).split(","):
                if part.strip():
                    slugs.append(part.strip())
        if slugs:
            list_slugs = slugs

    try:
        email = clean_address(raw_email)
    except ValueError:
        return await status_page(
            request,
            _("Invalid email address"),
            _("Please enter a valid email address and try again."),
            status=422,
        )

    settings = services_of(Settings)
    request.app.background(
        partial(subscribe, email, name, list_slugs=list_slugs, source=source or "web_form")
    )
    if settings.require_double_opt_in:
        return await _check_your_inbox(request)
    return await status_page(
        request,
        _("You're subscribed"),
        _("Thanks for subscribing. You'll receive future updates in your inbox."),
    )


async def _check_your_inbox(request: Request) -> Response:
    return await status_page(
        request,
        _("Check your inbox"),
        _("If this address is not already subscribed, we sent a confirmation link."),
    )


async def _confirmed(request: Request) -> Response:
    return await status_page(
        request, _("You're subscribed"), _("Your email address has been confirmed.")
    )


async def _unsubscribed(request: Request) -> Response:
    return await status_page(
        request,
        _("You've been unsubscribed"),
        _("You will no longer receive newsletter emails from us."),
    )


async def _status_of(subscriber_id: int) -> str:
    async with db.session(read_only=True) as session:
        subscriber = await session.get(Subscriber, subscriber_id)
        return subscriber.status if subscriber is not None else ""


async def show_confirm(request: Request) -> Response:
    """Render the scanner-safe confirmation page (GET does not mutate state)."""
    sub_id = parse_positive_int64(request, "subscriber", _("Subscriber not found."))
    status = await _status_of(sub_id)
    if status == "confirmed":
        return await _confirmed(request)
    if status == "unsubscribed":
        return await dead_link(request)
    return view(
        "newsletter::public/action",
        public_context(
            request,
            heading=_("Confirm your subscription"),
            message=_("Click the button below to confirm your newsletter subscription."),
            action_url=request.full_url,
            button_label=_("Confirm subscription"),
        ),
    )


async def store_confirm(request: Request) -> Response:
    """Complete double opt-in confirmation via signed POST."""
    sub_id = parse_positive_int64(request, "subscriber", _("Subscriber not found."))
    token = request.query_params.get("token", "").strip()
    confirmed = await confirm_subscriber(sub_id, token)
    if confirmed is None:
        return await dead_link(request)
    return await _confirmed(request)


async def show_unsubscribe(request: Request) -> Response:
    """Render the scanner-safe unsubscribe page (GET does not mutate state)."""
    sub_id = parse_positive_int64(request, "subscriber", _("Subscriber not found."))
    if await _status_of(sub_id) == "unsubscribed":
        return await _unsubscribed(request)
    return view(
        "newsletter::public/action",
        public_context(
            request,
            heading=_("Unsubscribe from newsletter"),
            message=_("Click the button below to stop receiving newsletter emails."),
            action_url=request.full_url,
            button_label=_("Unsubscribe"),
        ),
    )


async def store_unsubscribe(request: Request) -> Response:
    """Unsubscribe via signed POST (including RFC 8058 one-click POST)."""
    sub_id = parse_positive_int64(request, "subscriber", _("Subscriber not found."))
    token = request.query_params.get("token", "").strip()
    unsubscribed = await unsubscribe_subscriber(sub_id, token)
    if unsubscribed is None:
        return await dead_link(request)
    return await _unsubscribed(request)


async def show_preferences(request: Request) -> Response:
    """Render the subscriber preference center (name + public list checkboxes)."""
    sub_id = parse_positive_int64(request, "subscriber", _("Subscriber not found."))
    token = request.query_params.get("token", "").strip()
    sub = await verify_preferences_subscriber(sub_id, token)
    if sub is None:
        return await dead_link(request)
    public_lists = await list_public_lists()
    member_ids = set(await subscriber_list_ids(sub.id))
    return view(
        "newsletter::public/preferences",
        public_context(
            request,
            subscriber=sub,
            lists=public_lists,
            member_ids=member_ids,
            action_url=request.full_url,
            unsubscribe_link=unsubscribe_url(sub.id, sub.email),
            saved=False,
        ),
    )


async def update_preferences(request: Request) -> Response:
    """Save subscriber name and public list selections from the preference center."""
    sub_id = parse_positive_int64(request, "subscriber", _("Subscriber not found."))
    token = request.query_params.get("token", "").strip()
    form = await request.form()
    name = str(form.get("name") or "").strip()
    raw_ids = form.getlist("list_ids") if hasattr(form, "getlist") else []
    selected_ids = [int(v) for v in raw_ids if isinstance(v, str) and v.isdigit()]

    updated = await update_subscriber_preferences(sub_id, token, name=name, list_ids=selected_ids)
    if updated is None:
        return await dead_link(request)
    public_lists = await list_public_lists()
    member_ids = set(await subscriber_list_ids(updated.id))
    return view(
        "newsletter::public/preferences",
        public_context(
            request,
            subscriber=updated,
            lists=public_lists,
            member_ids=member_ids,
            action_url=request.full_url,
            unsubscribe_link=unsubscribe_url(updated.id, updated.email),
            saved=True,
        ),
    )


async def archive_index(request: Request) -> Response:
    """Public web archive listing sent public issues and a signup form."""
    settings = services_of(Settings)
    if not settings.enable_archive:
        raise NotFoundError(_("Newsletter archive is disabled."))

    list_slug = request.query_params.get("list", "").strip().lower()
    active_list: NewsletterList | None = None
    stmt = sa.select(NewsletterIssue).where(
        NewsletterIssue.status == "sent",
        NewsletterIssue.is_public.is_(True),
    )
    if list_slug:
        async with db.session(read_only=True) as session:
            active_list = (
                await session.scalars(
                    sa.select(NewsletterList).where(
                        NewsletterList.slug == list_slug,
                        NewsletterList.is_public.is_(True),
                    )
                )
            ).first()
        if active_list is not None:
            stmt = stmt.where(NewsletterIssue.list_id == active_list.id)
    stmt = stmt.order_by(NewsletterIssue.sent_at.desc(), NewsletterIssue.id.desc())

    async with db.session(read_only=True) as session:
        page = max(1, request.query_int("page", 1))
        paged = await orm.paginate(session, stmt, page=page, per_page=settings.archive_per_page)
        if page > paged.last_page:
            paged = await orm.paginate(
                session, stmt, page=paged.last_page, per_page=settings.archive_per_page
            )

    public_lists = await list_public_lists()
    return view(
        "newsletter::public/archive_index",
        public_context(
            request,
            issues=paged.items,
            paginator=paged,
            lists=public_lists,
            active_list=active_list,
        ),
    )


async def archive_show(request: Request) -> Response:
    """Public web view of a single sent public newsletter issue."""
    settings = services_of(Settings)
    if not settings.enable_archive:
        raise NotFoundError(_("Newsletter archive is disabled."))

    slug = lookup_slug(str(request.path_params.get("slug", "")))
    async with db.session(read_only=True) as session:
        issue = (
            await session.scalars(
                sa.select(NewsletterIssue).where(
                    NewsletterIssue.slug == slug,
                    NewsletterIssue.status == "sent",
                    NewsletterIssue.is_public.is_(True),
                )
            )
        ).first()
    if issue is None:
        raise NotFoundError(_("Newsletter issue not found."))

    from karu_contrib.newsletter.pages_integration import pages_available

    body_html = await render_issue_html(issue)
    public_lists = await list_public_lists()
    return view(
        "newsletter::public/archive_show",
        public_context(
            request,
            issue=issue,
            body_html=body_html,
            lists=public_lists,
            builder_styles=issue.is_visual and pages_available(),
        ),
    )


async def track_open(request: Request) -> Response:
    """Record a verified open-tracking pixel hit and return a 1x1 transparent GIF."""
    token = str(request.path_params.get("token", "")).removesuffix(".gif").strip()
    delivery_id = verify_open_token(token)
    if delivery_id is not None:
        await record_open(delivery_id)
    return (
        Response(body=PIXEL_GIF, status=200)
        .with_header("content-type", "image/gif")
        .with_header("cache-control", "no-store, no-cache, must-revalidate, max-age=0")
    )


async def track_click(request: Request) -> Response:
    """Verify a signed click-tracking token, record the click, and redirect."""
    token = str(request.path_params.get("token", "")).strip()
    verified = verify_click_token(token)
    if verified is None:
        return await dead_link(request)
    delivery_id, target_url = verified
    await record_click(delivery_id, target_url)
    return redirect(target_url, status=302)


async def _recent_public_issues(limit: int = 30) -> list[NewsletterIssue]:
    async with db.session(read_only=True) as session:
        return list(
            (
                await session.scalars(
                    sa.select(NewsletterIssue)
                    .where(
                        NewsletterIssue.status == "sent",
                        NewsletterIssue.is_public.is_(True),
                    )
                    .order_by(NewsletterIssue.sent_at.desc(), NewsletterIssue.id.desc())
                    .limit(limit)
                )
            ).all()
        )


async def rss_feed(request: Request) -> Response:
    """Serve an RSS 2.0 feed of recent sent public newsletter issues."""
    from karu_contrib.newsletter.feeds import render_rss_feed

    settings = services_of(Settings)
    if not settings.enable_archive:
        raise NotFoundError(_("Newsletter archive is disabled."))
    issues = await _recent_public_issues()
    xml_bytes = render_rss_feed(
        issues,
        site_name=settings.site_name(request.app),
        archive_url=request.app.urls.route("newsletter.public.archive.index"),
        issue_url_fn=lambda slug: request.app.urls.route("newsletter.public.archive.show", slug),
    )
    return Response(body=xml_bytes, status=200).with_header(
        "content-type", "application/rss+xml; charset=utf-8"
    )


async def atom_feed(request: Request) -> Response:
    """Serve an Atom 1.0 feed of recent sent public newsletter issues."""
    from karu_contrib.newsletter.feeds import render_atom_feed

    settings = services_of(Settings)
    if not settings.enable_archive:
        raise NotFoundError(_("Newsletter archive is disabled."))
    issues = await _recent_public_issues()
    xml_bytes = render_atom_feed(
        issues,
        site_name=settings.site_name(request.app),
        archive_url=request.app.urls.route("newsletter.public.archive.index"),
        feed_url=request.app.urls.route("newsletter.public.archive.atom"),
        issue_url_fn=lambda slug: request.app.urls.route("newsletter.public.archive.show", slug),
    )
    return Response(body=xml_bytes, status=200).with_header(
        "content-type", "application/atom+xml; charset=utf-8"
    )


async def bounce_webhook(request: Request) -> Response:
    """Accept authenticated bounce/complaint webhook JSON and suppress affected subscribers."""
    import secrets

    from karu.web import json_response

    from karu_contrib.newsletter.suppression import record_bounce, record_complaint

    settings = services_of(Settings)
    if not settings.bounce_webhook_secret:
        abort(404, _("Bounce webhook is not configured."))

    auth_header = request.headers.get("authorization", "")
    supplied = (
        auth_header[7:].strip()
        if auth_header.lower().startswith("bearer ")
        else request.headers.get("x-newsletter-secret", "").strip()
    )
    if not supplied or not secrets.compare_digest(supplied, settings.bounce_webhook_secret):
        abort(403, _("Invalid webhook secret."))

    try:
        payload = await request.json()
    except Exception:
        return json_response({"error": "Invalid JSON payload."}, status=422)

    events = payload.get("events") if isinstance(payload, dict) else None
    if not isinstance(events, list):
        events = [payload] if isinstance(payload, dict) else []

    suppressed = 0
    for item in events:
        if not isinstance(item, dict):
            continue
        raw_email = str(item.get("email") or item.get("recipient") or "").strip()
        if not raw_email:
            continue
        kind = str(item.get("type") or item.get("event") or "bounce").strip().lower()
        reason = str(item.get("reason") or item.get("description") or "").strip()
        try:
            if "complaint" in kind or "spam" in kind or "abuse" in kind:
                res = await record_complaint(raw_email, reason=reason or "Spam complaint")
            else:
                res = await record_bounce(raw_email, reason=reason or "Hard bounce")
            if res is not None:
                suppressed += 1
        except ValueError:
            continue

    return json_response({"ok": True, "suppressed": suppressed})
