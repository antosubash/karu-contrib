"""Newsletter issue rendering (Markdown or visual blocks) and email construction."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from functools import partial

from karu import require_app, services_of
from karu.i18n import gettext as _
from karu.mail import Address, Email, branded_html
from markupsafe import Markup

from karu_contrib.newsletter.markdown import extract_blocks_text, render_markdown, strip_markdown
from karu_contrib.newsletter.models import NewsletterIssue
from karu_contrib.newsletter.pages_integration import render_blocks_html
from karu_contrib.newsletter.settings import Settings
from karu_contrib.newsletter.tracking import inject_tracking

__all__ = [
    "MAIL_SECONDS",
    "apply_sender",
    "issue_mails",
    "render_issue_html",
    "render_issue_plain",
    "send_test_issue",
    "subject_line",
]

MAIL_SECONDS = 60.0
"""How long one mail may take before it counts as failed."""


def apply_sender(email: Email, settings: Settings) -> Email:
    """Apply configured ``from_email`` / ``from_name`` when set on ``NewsletterPackage``."""
    if settings.from_email:
        email.from_(Address(settings.from_email, settings.from_name))
    return email


def subject_line(issue: NewsletterIssue) -> str:
    """Return a single-line email subject safe for SMTP headers."""
    return " ".join(issue.subject.split())


async def render_issue_html(issue: NewsletterIssue, *, absolute: bool = False) -> Markup:
    """Render an issue's body (Markdown or Page Builder blocks) to safe HTML."""
    if issue.is_visual and issue.blocks:
        return await render_blocks_html(issue.blocks, locale=issue.locale, absolute=absolute)
    return render_markdown(issue.body_markdown, absolute=absolute)


def render_issue_plain(issue: NewsletterIssue, *, absolute: bool = False) -> str:
    """Render a clean plain-text version of an issue for multipart emails."""
    if issue.is_visual and issue.blocks:
        return extract_blocks_text(issue.blocks)
    return strip_markdown(issue.body_markdown, absolute=absolute)


async def issue_mails(
    issue: NewsletterIssue,
) -> Callable[[str, str, int | None], Email]:
    """Return a builder ``(unsub_link, prefs_link, delivery_id) -> Email`` for ``issue``."""
    settings = services_of(Settings)
    app = require_app("karu_contrib.newsletter")
    subject = subject_line(issue)
    preview_text = issue.preview_text
    base_html = str(await render_issue_html(issue, absolute=True))
    body_plain = render_issue_plain(issue, absolute=True)
    site_name = settings.site_name(app)

    def build_mail(
        unsub_link: str,
        prefs_link: str,
        delivery_id: int | None = None,
    ) -> Email:
        rendered_html = base_html
        if delivery_id is not None and (settings.track_opens or settings.track_clicks):
            rendered_html = inject_tracking(
                rendered_html,
                delivery_id,
                track_opens=settings.track_opens,
                track_clicks=settings.track_clicks,
                exclude_urls=(unsub_link, prefs_link),
            )
        footer_plain = (
            f"\n\n---\n{_('Manage preferences')}: {prefs_link}\n{_('Unsubscribe')}: {unsub_link}\n"
        )
        mail = (
            Email()
            .subject(subject)
            .text(f"{body_plain}{footer_plain}")
            .view(
                "newsletter::mail/issue",
                {
                    "site_name": site_name,
                    "subject": subject,
                    "preview_text": preview_text,
                    "body_html": Markup(rendered_html),  # noqa: S704 - sanitized by render_issue_html
                    "unsubscribe_url": unsub_link,
                    "preferences_url": prefs_link,
                    "layout": partial(branded_html, brand=settings.brand_of(app)),
                },
            )
        )
        return apply_sender(mail, settings)

    return build_mail


async def send_test_issue(issue: NewsletterIssue, to: str) -> None:
    """Mail ``issue`` as readers will get it to ``to``, without tracking or counting as sent."""
    app = require_app("karu_contrib.newsletter")
    link = app.urls.route("newsletter.issues.show", issue.id)
    builder = await issue_mails(issue)
    mail = builder(link, link, None)
    mail.subject(_("[Test] {subject}").format(subject=subject_line(issue)))
    async with asyncio.timeout(MAIL_SECONDS):
        await app.mail.to(to).send(mail)
