"""Optional runtime bridge from ``karu_contrib.content`` to ``karu_contrib.newsletter``."""

from __future__ import annotations

from typing import Any

from karu import App, require_app
from karu.i18n import gettext as _

from karu_contrib.content.languages import in_content_language
from karu_contrib.content.models import ContentEntry
from karu_contrib.content.urls import entry_absolute_url

__all__ = [
    "create_issue_from_entry",
    "newsletter_available",
    "newsletter_studio_url",
    "newsletter_subscribe_url",
]


def newsletter_available(app: App | None = None) -> bool:
    """Return True when ``karu_contrib.newsletter.NewsletterPackage`` is registered on ``app``."""
    target = app or require_app("karu_content")
    return target.urls.has("newsletter.public.subscribe")


def newsletter_subscribe_url(app: App | None = None) -> str | None:
    """Return the public newsletter subscribe path when ``NewsletterPackage`` is registered."""
    target = app or require_app("karu_content")
    if not target.urls.has("newsletter.public.subscribe"):
        return None
    return target.urls.route_path("newsletter.public.subscribe")


def newsletter_studio_url(app: App | None = None) -> str | None:
    """Return the Newsletter Studio path when ``NewsletterPackage`` is registered."""
    target = app or require_app("karu_content")
    if not target.urls.has("newsletter.index"):
        return None
    return target.urls.route_path("newsletter.index")


def _extract_blocks_text(blocks: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for block in blocks:
        raw_props = block.get("props")
        props: dict[str, Any] = raw_props if isinstance(raw_props, dict) else {}
        for key in ("heading", "title", "text", "body", "subtitle", "quote"):
            val = props.get(key)
            if isinstance(val, str) and val.strip():
                lines.append(val.strip())
        raw_slots = block.get("slots")
        slots: dict[str, Any] = raw_slots if isinstance(raw_slots, dict) else {}
        for slot_blocks in slots.values():
            if isinstance(slot_blocks, list):
                nested = _extract_blocks_text(slot_blocks)
                if nested:
                    lines.append(nested)
    return "\n\n".join(lines)


async def create_issue_from_entry(
    entry: ContentEntry,
    *,
    author_id: str | None = None,
) -> tuple[Any, str]:
    """Create a draft ``NewsletterIssue`` in ``karu_contrib.newsletter`` from ``entry``.

    Returns ``(issue, edit_url)``.
    """
    from karu_contrib.newsletter import create_issue

    public_url = entry_absolute_url(entry)
    parts: list[str] = []
    if entry.summary.strip():
        parts.append(entry.summary.strip())
    if entry.body_format == "markdown" and entry.body_markdown.strip():
        parts.append(entry.body_markdown.strip())
    elif entry.is_visual and entry.blocks:
        extracted = _extract_blocks_text(entry.blocks)
        if extracted:
            parts.append(extracted)
    if public_url:
        with in_content_language(entry.locale):
            parts.append(f"[{_('Read online')}]({public_url})")
    body = "\n\n".join(parts)

    issue = await create_issue(
        subject=entry.title,
        preview_text=entry.summary[:300],
        body_markdown=body,
        locale=entry.locale,
        author_id=author_id,
        source_ref=f"content:entry:{entry.id}",
    )
    app = require_app("karu_content")
    edit_url = app.urls.route_path("newsletter.issues.edit", issue.id)
    return issue, edit_url
