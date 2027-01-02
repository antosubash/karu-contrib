"""Optional inline Page Builder block editor for ``NewsletterIssue.blocks``."""

from __future__ import annotations

from karu import db, services_of
from karu.db import NotFoundError
from karu.i18n import gettext as _
from karu.web import Request, Response, abort, json_response

from karu_contrib.newsletter.models import NewsletterIssue
from karu_contrib.newsletter.pages_integration import pages_available
from karu_contrib.newsletter.urls import address, parse_positive_int64


def _issue_record(issue: NewsletterIssue) -> dict[str, object]:
    return {
        "id": issue.id,
        "title": issue.subject,
        "slug": issue.slug,
        "locale": issue.locale,
        "description": issue.preview_text,
        "og_image": "",
        "canonical_url": "",
        "status": issue.status,
        "is_published": issue.status == "sent",
        "has_unpublished_changes": False,
        "public_url": address("issues.show", issue.id),
    }


async def edit(request: Request) -> Response:
    """Open ``karu_contrib.pages`` drag-and-drop editor for ``issue.blocks``."""
    if not pages_available():
        abort(404, _("Visual block authoring requires PagesPackage."))

    from karu_contrib.pages.studio import editor_view

    issue_id = parse_positive_int64(request, "issue", _("Newsletter issue not found."))
    async with db.session(read_only=True) as session:
        issue = await session.get(NewsletterIssue, issue_id)
        if issue is None:
            raise NotFoundError(_("Newsletter issue not found."))

    record = _issue_record(issue)
    return await editor_view(
        kind="newsletter_issue",
        record=record,
        blocks=issue.blocks or [],
        urls={
            "save": address("issues.blocks.update", issue.id),
            "snapshots": "",
            "snapshots_page": "",
            "create_snapshot": "",
            "public": str(record["public_url"]),
            "index": address("issues.edit", issue.id),
        },
        context={
            "page": record,
            "public_url": record["public_url"],
            "chrome_options": {"header": (), "footer": ()},
            "header_ref": "",
            "footer_ref": "",
            "back_url": address("issues.edit", issue.id),
            "back_label": _("Back to issue"),
            "hide_publish": True,
            "live_label": _("Preview & Send"),
        },
    )


async def update(request: Request) -> Response:
    """Validate and save inline Page Builder ``blocks`` JSON onto ``NewsletterIssue``."""
    if not pages_available():
        abort(404, _("Visual block authoring requires PagesPackage."))

    from karu_contrib.pages import BlockValidationError, validate_blocks
    from karu_contrib.pages.settings import Settings as PagesSettings

    issue_id = parse_positive_int64(request, "issue", _("Newsletter issue not found."))
    try:
        payload = await request.json()
    except ValueError:
        return json_response({"error": _("Request body must be valid JSON.")}, status=422)
    if not isinstance(payload, dict):
        return json_response({"error": _("Request body must be a JSON object.")}, status=422)

    raw_blocks = payload.get("blocks", [])
    pages_settings = services_of(PagesSettings)
    try:
        validated = validate_blocks(raw_blocks, registry=pages_settings.registry)
    except BlockValidationError as exc:
        return json_response(
            {"error": str(exc), "errors": getattr(exc, "errors", {})},
            status=422,
        )

    async with db.session() as session:
        issue = await session.get(NewsletterIssue, issue_id, with_for_update=True)
        if issue is None:
            raise NotFoundError(_("Newsletter issue not found."))
        if not issue.is_editable:
            return json_response(
                {"error": _("Sent issues cannot be edited.")},
                status=409,
            )
        issue.body_format = "blocks"
        issue.blocks = validated
        if isinstance(payload.get("title"), str) and payload["title"].strip():
            issue.subject = payload["title"].strip()[:255]
        if isinstance(payload.get("description"), str):
            issue.preview_text = payload["description"].strip()[:300]
        await session.flush()
        record = _issue_record(issue)

    return json_response({"ok": True, "blocks": validated, **record})
