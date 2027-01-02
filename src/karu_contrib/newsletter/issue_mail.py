"""Newsletter issue rendering (Markdown or visual blocks) and email construction."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from functools import partial

from karu import require_app, services_of
from karu.i18n import gettext as _
from karu.mail import Address, Email, branded_html
from markupsafe import Markup

from karu_contrib.newsletter.email_html import inline_email_styles
from karu_contrib.newsletter.markdown import extract_blocks_text, render_markdown, strip_markdown
from karu_contrib.newsletter.models import NewsletterIssue, NewsletterList, Subscriber
from karu_contrib.newsletter.pages_integration import render_blocks_html
from karu_contrib.newsletter.personalize import render_merge_tags
from karu_contrib.newsletter.settings import Settings
from karu_contrib.newsletter.tracking import inject_tracking

__all__ = [
    "MAIL_SECONDS",
    "apply_sender",
    "issue_mails",
    "render_issue_html",
    "render_issue_plain",
    "send_test_issue",
    "send_welcome_email",
    "subject_line",
]

MAIL_SECONDS = 60.0
"""How long one mail may take before it counts as failed."""


def apply_sender(
    email: Email,
    settings: Settings,
    target_list: NewsletterList | None = None,
) -> Email:
    """Apply per-list or package ``from_email``, ``from_name``, and ``reply_to`` headers."""
    from_email = (target_list.from_email if target_list else "") or (settings.from_email or "")
    from_name = (target_list.from_name if target_list else "") or settings.from_name
    reply_to = (target_list.reply_to if target_list else "") or settings.reply_to
    if from_email:
        email.from_(Address(from_email, from_name))
    if reply_to:
        email.reply_to(reply_to)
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
    *,
    target_list: NewsletterList | None = None,
) -> Callable[[str, str, int | None, Subscriber | None], Email]:
    """Return a builder ``(unsub_link, prefs_link, delivery_id, subscriber) -> Email``."""
    settings = services_of(Settings)
    app = require_app("karu_contrib.newsletter")
    raw_subject = subject_line(issue)
    raw_preview = issue.preview_text
    raw_html = str(await render_issue_html(issue, absolute=True))
    if issue.is_visual:
        raw_html = inline_email_styles(raw_html)
    raw_plain = render_issue_plain(issue, absolute=True)
    site_name = (target_list.from_name if target_list and target_list.from_name else "") or (
        settings.site_name(app)
    )
    postal_address = settings.postal_address
    footer_text = settings.footer_text

    def build_mail(
        unsub_link: str,
        prefs_link: str,
        delivery_id: int | None = None,
        subscriber: Subscriber | None = None,
    ) -> Email:
        sub_name = subscriber.name if subscriber is not None else ""
        sub_email = subscriber.email if subscriber is not None else ""
        sub_fields = subscriber.custom_fields if subscriber is not None else None

        subject = " ".join(
            render_merge_tags(
                raw_subject, name=sub_name, email=sub_email, custom_fields=sub_fields
            ).split()
        )
        preview_text = render_merge_tags(
            raw_preview, name=sub_name, email=sub_email, custom_fields=sub_fields
        )
        rendered_html = render_merge_tags(
            raw_html,
            name=sub_name,
            email=sub_email,
            custom_fields=sub_fields,
            escape_html=True,
        )
        body_plain = render_merge_tags(
            raw_plain, name=sub_name, email=sub_email, custom_fields=sub_fields
        )

        if delivery_id is not None and (settings.track_opens or settings.track_clicks):
            rendered_html = inject_tracking(
                rendered_html,
                delivery_id,
                track_opens=settings.track_opens,
                track_clicks=settings.track_clicks,
                exclude_urls=(unsub_link, prefs_link),
            )

        footer_parts = [
            f"{_('Manage preferences')}: {prefs_link}",
            f"{_('Unsubscribe')}: {unsub_link}",
        ]
        if footer_text:
            footer_parts.append(footer_text)
        if postal_address:
            footer_parts.append(postal_address)
        footer_plain = "\n\n---\n" + "\n".join(footer_parts) + "\n"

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
                    "postal_address": postal_address,
                    "footer_text": footer_text,
                    "layout": partial(branded_html, brand=settings.brand_of(app)),
                },
            )
        )
        return apply_sender(mail, settings, target_list)

    return build_mail


async def send_test_issue(issue: NewsletterIssue, to: str) -> None:
    """Mail ``issue`` as readers will get it to ``to``, without tracking or counting as sent."""
    app = require_app("karu_contrib.newsletter")
    link = app.urls.route("newsletter.issues.show", issue.id)
    builder = await issue_mails(issue)
    mail = builder(link, link, None, None)
    rendered_subj = " ".join(render_merge_tags(subject_line(issue)).split())
    mail.subject(_("[Test] {subject}").format(subject=rendered_subj))
    async with asyncio.timeout(MAIL_SECONDS):
        await app.mail.to(to).send(mail)


async def send_welcome_email(
    subscriber: Subscriber,
    *,
    unsub_link: str,
    prefs_link: str,
    target_list: NewsletterList | None = None,
) -> bool:
    """Queue an automated welcome email if configured on ``target_list`` or ``Settings``."""
    settings = services_of(Settings)
    subject_tpl = (
        target_list.welcome_subject if target_list and target_list.welcome_subject else ""
    ) or settings.welcome_subject
    body_tpl = (
        target_list.welcome_markdown if target_list and target_list.welcome_markdown else ""
    ) or settings.welcome_markdown
    if not subject_tpl or not body_tpl.strip():
        return False

    app = require_app("karu_contrib.newsletter")
    site_name = (target_list.from_name if target_list and target_list.from_name else "") or (
        settings.site_name(app)
    )
    subject = " ".join(
        render_merge_tags(
            subject_tpl,
            name=subscriber.name,
            email=subscriber.email,
            custom_fields=subscriber.custom_fields,
        ).split()
    )
    rendered_md = render_merge_tags(
        body_tpl,
        name=subscriber.name,
        email=subscriber.email,
        custom_fields=subscriber.custom_fields,
    )
    body_html = str(render_markdown(rendered_md, absolute=True))
    body_plain = strip_markdown(rendered_md, absolute=True)
    footer_parts = [
        f"{_('Manage preferences')}: {prefs_link}",
        f"{_('Unsubscribe')}: {unsub_link}",
    ]
    if settings.footer_text:
        footer_parts.append(settings.footer_text)
    if settings.postal_address:
        footer_parts.append(settings.postal_address)
    footer_plain = "\n\n---\n" + "\n".join(footer_parts) + "\n"

    mail = (
        Email()
        .subject(subject)
        .text(f"{body_plain}{footer_plain}")
        .view(
            "newsletter::mail/issue",
            {
                "site_name": site_name,
                "subject": subject,
                "preview_text": "",
                "body_html": Markup(body_html),  # noqa: S704 - sanitized by render_markdown
                "unsubscribe_url": unsub_link,
                "preferences_url": prefs_link,
                "postal_address": settings.postal_address,
                "footer_text": settings.footer_text,
                "layout": partial(branded_html, brand=settings.brand_of(app)),
            },
        )
    )
    apply_sender(mail, settings, target_list)
    await app.mail.to(subscriber.email).queue(mail)
    return True
