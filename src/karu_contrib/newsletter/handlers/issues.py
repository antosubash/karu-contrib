"""Newsletter issue CRUD, preview, scheduling, test sends, dispatch, and analytics handlers."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from karu import db, require_app, services_of
from karu.auth import user
from karu.db import NotFoundError
from karu.i18n import gettext as _
from karu.view import view
from karu.web import Request, Response, redirect

from karu_contrib.newsletter.engine import (
    clean_address,
    count_confirmed,
    create_issue,
    dispatch_issue,
    find_issue,
    issue_metrics,
    schedule_issue,
    unique_issue_slug,
    unschedule_issue,
)
from karu_contrib.newsletter.issue_mail import render_issue_html, send_test_issue
from karu_contrib.newsletter.lists import list_all_lists
from karu_contrib.newsletter.menu import studio_nav
from karu_contrib.newsletter.models import NewsletterIssue, NewsletterList
from karu_contrib.newsletter.pages_integration import pages_available
from karu_contrib.newsletter.settings import Settings
from karu_contrib.newsletter.sync_markdown import import_issue_markdown
from karu_contrib.newsletter.urls import address, parse_positive_int64


def _parse_scheduled_at(raw: str) -> datetime | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        tz_name = require_app("karu_contrib.newsletter").config.app.timezone
        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            tz = UTC
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(UTC)


def _format_local_input(dt: datetime | None) -> str:
    if dt is None:
        return ""
    tz_name = require_app("karu_contrib.newsletter").config.app.timezone
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = UTC
    return dt.astimezone(tz).strftime("%Y-%m-%dT%H:%M")


async def index(request: Request) -> Response:
    """List all newsletter issues with status, target list, and engagement stats."""
    async with db.session(read_only=True) as session:
        issues = list(
            (
                await session.scalars(
                    sa.select(NewsletterIssue).order_by(NewsletterIssue.updated_at.desc())
                )
            ).all()
        )
    lists = await list_all_lists()
    lists_by_id = {lst.id: lst for lst in lists}
    confirmed_count = await count_confirmed()
    return view(
        "newsletter::studio/issues_index",
        {
            **studio_nav(request, "issues"),
            "issues": issues,
            "lists_by_id": lists_by_id,
            "confirmed_count": confirmed_count,
        },
    )


async def create(request: Request) -> Response:
    """Show the new newsletter issue form."""
    lists = await list_all_lists()
    return view(
        "newsletter::studio/issue_form",
        {
            **studio_nav(request, "issues"),
            "issue": None,
            "lists": lists,
            "pages_available": pages_available(),
            "scheduled_local": "",
            "errors": {},
            "form_action": address("issues.store"),
        },
    )


async def store(request: Request) -> Response:
    """Create a draft (or scheduled) newsletter issue."""
    form = await request.form()
    subject = str(form.get("subject") or "").strip()
    preview_text = str(form.get("preview_text") or "").strip()[:300]
    body_markdown = str(form.get("body_markdown") or "")
    raw_list_id = str(form.get("list_id") or "").strip()
    list_id = int(raw_list_id) if raw_list_id.isdigit() else None
    is_public = bool(form.get("is_public"))
    raw_scheduled = str(form.get("scheduled_at") or "").strip()
    action = str(form.get("action") or "")
    has_pages = pages_available()
    raw_format = str(form.get("body_format") or "markdown").strip()
    body_format = (
        "blocks" if has_pages and (action == "visual" or raw_format == "blocks") else "markdown"
    )

    errors: dict[str, str] = {}
    if not subject:
        errors["subject"] = _("Subject is required.")
    scheduled_at: datetime | None = None
    if raw_scheduled:
        try:
            scheduled_at = _parse_scheduled_at(raw_scheduled)
        except ValueError:
            errors["scheduled_at"] = _("Enter a valid schedule date and time.")

    if errors:
        lists = await list_all_lists()
        return view(
            "newsletter::studio/issue_form",
            {
                **studio_nav(request, "issues"),
                "issue": None,
                "lists": lists,
                "pages_available": has_pages,
                "scheduled_local": raw_scheduled,
                "submitted": {
                    "subject": subject,
                    "preview_text": preview_text,
                    "body_markdown": body_markdown,
                    "body_format": body_format,
                    "list_id": list_id,
                    "is_public": is_public,
                },
                "errors": errors,
                "form_action": address("issues.store"),
            },
            status=422,
        )

    current = user()
    actor_id = str(current.auth_id()) if current is not None else None
    issue = await create_issue(
        subject=subject,
        preview_text=preview_text,
        body_format=body_format,
        body_markdown=body_markdown,
        list_id=list_id,
        is_public=is_public,
        author_id=actor_id,
    )
    if scheduled_at is not None:
        await schedule_issue(issue.id, scheduled_at)
        request.session.flash("newsletter_notice", _("Issue saved and scheduled."))
    else:
        request.session.flash("newsletter_notice", _("Issue saved."))
    if action == "visual" and has_pages:
        return redirect(address("issues.blocks.edit", issue.id), status=303)
    return redirect(address("issues.edit", issue.id), status=303)


async def import_md(request: Request) -> Response:
    """Import a Markdown (``.md``) file or pasted Markdown with frontmatter as a draft issue."""
    form = await request.form()
    md_file = form.get("md_file")
    md_text = form.get("md_text")
    raw: bytes | str = ""
    fallback_name = "issue"

    if md_file is not None and not isinstance(md_file, str):
        uploaded = await md_file.read()
        if uploaded.strip():
            filename = getattr(md_file, "filename", None) or ""
            if filename:
                fallback_name = Path(filename).stem or "issue"
            raw = uploaded
    if not raw and isinstance(md_text, str) and md_text.strip():
        raw = md_text

    if not raw or (isinstance(raw, bytes) and not raw.strip()):
        request.session.flash(
            "newsletter_error",
            _("Choose a Markdown (.md) file or paste Markdown content to import."),
        )
        return redirect(address("issues.index"), status=303)

    current = user()
    actor_id = str(current.auth_id()) if current is not None else None
    try:
        issue = await import_issue_markdown(
            raw,
            fallback_name=fallback_name,
            author_id=actor_id,
        )
    except (ValueError, UnicodeDecodeError) as exc:
        request.session.flash("newsletter_error", str(exc))
        return redirect(address("issues.index"), status=303)

    request.session.flash(
        "newsletter_notice",
        _("Imported '{subject}' from Markdown.").format(subject=issue.subject),
    )
    return redirect(address("issues.edit", issue.id), status=303)


async def show(request: Request) -> Response:
    """Show issue preview, delivery status, and open/click metrics."""
    issue_id = parse_positive_int64(request, "issue", _("Newsletter issue not found."))
    issue = await find_issue(issue_id)
    target_list: NewsletterList | None = None
    if issue.list_id is not None:
        async with db.session(read_only=True) as session:
            target_list = await session.get(NewsletterList, issue.list_id)
    confirmed_count = await count_confirmed(issue.list_id)
    body_html = await render_issue_html(issue)
    metrics = await issue_metrics(issue.id)
    settings = services_of(Settings)
    archive_url = (
        address("public.archive.show", issue.slug)
        if settings.enable_archive and issue.status == "sent" and issue.is_public
        else ""
    )
    return view(
        "newsletter::studio/issue_show",
        {
            **studio_nav(request, "issues"),
            "issue": issue,
            "target_list": target_list,
            "body_html": body_html,
            "confirmed_count": confirmed_count,
            "metrics": metrics,
            "delivery_limits_summary": settings.delivery_limits.summary(),
            "archive_url": archive_url,
            "pages_available": pages_available(),
        },
    )


async def edit(request: Request) -> Response:
    """Show the editor for an existing newsletter issue."""
    issue_id = parse_positive_int64(request, "issue", _("Newsletter issue not found."))
    issue = await find_issue(issue_id)
    lists = await list_all_lists()
    confirmed_count = await count_confirmed(issue.list_id)
    return view(
        "newsletter::studio/issue_form",
        {
            **studio_nav(request, "issues"),
            "issue": issue,
            "lists": lists,
            "confirmed_count": confirmed_count,
            "pages_available": pages_available(),
            "scheduled_local": _format_local_input(issue.scheduled_at),
            "errors": {},
            "form_action": address("issues.update", issue.id),
        },
    )


async def update(request: Request) -> Response:
    """Update a draft or scheduled newsletter issue."""
    issue_id = parse_positive_int64(request, "issue", _("Newsletter issue not found."))
    form = await request.form()
    subject = str(form.get("subject") or "").strip()
    preview_text = str(form.get("preview_text") or "").strip()[:300]
    body_markdown = str(form.get("body_markdown") or "")
    raw_list_id = str(form.get("list_id") or "").strip()
    list_id = int(raw_list_id) if raw_list_id.isdigit() else None
    is_public = bool(form.get("is_public"))
    raw_scheduled = str(form.get("scheduled_at") or "").strip()
    raw_slug = str(form.get("slug") or "").strip()
    action = str(form.get("action") or "")
    has_pages = pages_available()
    raw_format = str(form.get("body_format") or "").strip()

    errors: dict[str, str] = {}
    if not subject:
        errors["subject"] = _("Subject is required.")
    scheduled_at: datetime | None = None
    if raw_scheduled:
        try:
            scheduled_at = _parse_scheduled_at(raw_scheduled)
        except ValueError:
            errors["scheduled_at"] = _("Enter a valid schedule date and time.")

    async with db.session() as session:
        issue = await session.get(NewsletterIssue, issue_id, with_for_update=True)
        if issue is None:
            raise NotFoundError(_("Newsletter issue not found."))
        if errors:
            lists = await list_all_lists()
            return view(
                "newsletter::studio/issue_form",
                {
                    **studio_nav(request, "issues"),
                    "issue": issue,
                    "lists": lists,
                    "pages_available": has_pages,
                    "scheduled_local": raw_scheduled,
                    "submitted": {
                        "subject": subject,
                        "preview_text": preview_text,
                        "body_markdown": body_markdown,
                        "body_format": raw_format or issue.body_format,
                        "list_id": list_id,
                        "is_public": is_public,
                    },
                    "errors": errors,
                    "form_action": address("issues.update", issue.id),
                },
                status=422,
            )

        issue.is_public = is_public
        if issue.is_editable:
            issue.subject = subject[:255]
            issue.preview_text = preview_text
            if action == "visual" and has_pages:
                issue.body_format = "blocks"
            elif raw_format == "markdown":
                issue.body_format = "markdown"
            elif raw_format == "blocks" and has_pages:
                issue.body_format = "blocks"
            if issue.body_format == "markdown":
                issue.body_markdown = body_markdown
            issue.list_id = list_id
            if raw_slug and raw_slug != issue.slug:
                issue.slug = await unique_issue_slug(raw_slug, exclude_id=issue.id)
            if scheduled_at is not None:
                issue.status = "scheduled"
                issue.scheduled_at = scheduled_at
            elif issue.status == "scheduled":
                issue.status = "draft"
                issue.scheduled_at = None
        await session.flush()

    if action == "visual" and has_pages:
        return redirect(address("issues.blocks.edit", issue_id), status=303)
    if action == "preview":
        return redirect(address("issues.show", issue_id), status=303)
    request.session.flash("newsletter_notice", _("Saved."))
    return redirect(address("issues.edit", issue_id), status=303)


async def unschedule(request: Request) -> Response:
    """Revert a scheduled issue back to draft."""
    issue_id = parse_positive_int64(request, "issue", _("Newsletter issue not found."))
    try:
        await unschedule_issue(issue_id)
    except (LookupError, ValueError) as exc:
        request.session.flash("newsletter_error", str(exc))
    else:
        request.session.flash("newsletter_notice", _("Schedule cancelled. Issue is now a draft."))
    return redirect(address("issues.show", issue_id), status=303)


async def confirm_send(request: Request) -> Response:
    """Show the confirmation step before queueing a newsletter send."""
    issue_id = parse_positive_int64(request, "issue", _("Newsletter issue not found."))
    issue = await find_issue(issue_id)
    confirmed_count = await count_confirmed(issue.list_id)
    target_list: NewsletterList | None = None
    if issue.list_id is not None:
        async with db.session(read_only=True) as session:
            target_list = await session.get(NewsletterList, issue.list_id)
    return view(
        "newsletter::studio/issue_confirm_send",
        {
            **studio_nav(request, "issues"),
            "issue": issue,
            "target_list": target_list,
            "confirmed_count": confirmed_count,
        },
    )


async def send(request: Request) -> Response:
    """Queue a draft or scheduled newsletter issue for delivery."""
    issue_id = parse_positive_int64(request, "issue", _("Newsletter issue not found."))
    try:
        count = await dispatch_issue(issue_id)
    except LookupError as exc:
        raise NotFoundError(_("Newsletter issue not found.")) from exc
    except ValueError as exc:
        request.session.flash("newsletter_error", str(exc))
        return redirect(address("issues.show", issue_id), status=303)
    request.session.flash(
        "newsletter_notice",
        _("Queued newsletter delivery for {count} subscriber(s).").format(count=count),
    )
    return redirect(address("issues.show", issue_id), status=303)


async def test_send(request: Request) -> Response:
    """Send a test email of the issue to a specified address (or the signed-in editor)."""
    issue_id = parse_positive_int64(request, "issue", _("Newsletter issue not found."))
    issue = await find_issue(issue_id)
    form = await request.form()
    raw_to = str(form.get("to") or "").strip()
    if not raw_to:
        current = user()
        raw_to = str(getattr(current, "email", "") or "").strip()
    try:
        to_addr = clean_address(raw_to)
    except ValueError:
        request.session.flash("newsletter_error", _("Please enter a valid test email address."))
        return redirect(address("issues.show", issue_id), status=303)

    await send_test_issue(issue, to_addr)
    request.session.flash(
        "newsletter_notice",
        _("Test email sent to {email}.").format(email=to_addr),
    )
    return redirect(address("issues.show", issue_id), status=303)


async def confirm_delete(request: Request) -> Response:
    """Show delete confirmation for an issue."""
    issue_id = parse_positive_int64(request, "issue", _("Newsletter issue not found."))
    issue = await find_issue(issue_id)
    return view(
        "newsletter::studio/confirm_delete",
        {
            **studio_nav(request, "issues"),
            "heading": _("Delete issue"),
            "message": _("Delete '{subject}' and its delivery history?").format(
                subject=issue.subject
            ),
            "delete_action": address("issues.destroy", issue.id),
            "cancel_url": address("issues.index"),
        },
    )


async def destroy(request: Request) -> Response:
    """Delete a newsletter issue."""
    issue_id = parse_positive_int64(request, "issue", _("Newsletter issue not found."))
    async with db.session() as session:
        issue = await session.get(NewsletterIssue, issue_id)
        if issue is None:
            raise NotFoundError(_("Newsletter issue not found."))
        await session.delete(issue)
        await session.flush()
    request.session.flash("newsletter_notice", _("Issue deleted."))
    return redirect(address("issues.index"), status=303)
