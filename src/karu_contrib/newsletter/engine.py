"""Self-hosted newsletter engine: double opt-in, lists, preferences, and queued delivery."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from typing import Any

import sqlalchemy as sa
from karu import dates, db, require_app, services_of
from karu.db import NotFoundError, UniqueViolationError
from karu.i18n import gettext as _
from karu.mail import Address, Email, notice_html
from karu.queue import job

from karu_contrib.newsletter.events import (
    NewsletterSent,
    SubscriberConfirmed,
    SubscriberPreferencesUpdated,
    SubscriberUnsubscribed,
    emit,
)
from karu_contrib.newsletter.issue_mail import MAIL_SECONDS as _MAIL_SECONDS
from karu_contrib.newsletter.issue_mail import (
    apply_sender,
    issue_mails,
    send_welcome_email,
    subject_line,
)
from karu_contrib.newsletter.lists import (
    add_subscriber_to_lists,
    resolve_list_ids,
    set_subscriber_lists,
    subscriber_list_ids,
)
from karu_contrib.newsletter.models import (
    ListMembership,
    NewsletterClick,
    NewsletterDelivery,
    NewsletterIssue,
    NewsletterList,
    Subscriber,
)
from karu_contrib.newsletter.segments import filter_subscribers_for_issue, normalize_tags
from karu_contrib.newsletter.settings import Settings
from karu_contrib.newsletter.suppression import is_hard_bounce_error, record_bounce
from karu_contrib.newsletter.throttling import (
    DeliveryLimits,
    acquire_send_slot,
    classify_delivery_error,
    next_retry_delay,
)
from karu_contrib.newsletter.urls import clean_slug

__all__ = [
    "CONFIRM_MAILS_PER_DAY",
    "CONFIRM_TTL",
    "IssueMetrics",
    "clean_address",
    "confirm_subscriber",
    "confirmation_url",
    "count_confirmed",
    "create_issue",
    "dispatch_issue",
    "duplicate_issue",
    "find_issue",
    "hash_token",
    "issue_metrics",
    "normalize_email",
    "pause_issue",
    "preferences_token",
    "preferences_url",
    "resume_issue",
    "retry_failed_deliveries",
    "schedule_issue",
    "send_newsletter_issue",
    "subscribe",
    "unique_issue_slug",
    "unschedule_issue",
    "unsubscribe_subscriber",
    "unsubscribe_token",
    "unsubscribe_url",
    "update_subscriber_preferences",
]

CONFIRM_TTL = timedelta(hours=48)
CONFIRM_MAILS_PER_DAY = 3
_MAX_ADDRESS_LEN = 254

_RUN_SECONDS = 30.0
_ABANDONED_AFTER = timedelta(minutes=5)
_JOB_TIMEOUT = timedelta(hours=1)


def normalize_email(raw: str) -> str:
    """Normalize an email address for lookup and storage."""
    return raw.strip().lower()


def clean_address(raw: str) -> str:
    """Return ``raw`` normalized without comments, or raise ``ValueError``."""
    cleaned = normalize_email(Address(raw).email)
    if len(cleaned) > _MAX_ADDRESS_LEN:
        raise ValueError("Email address is too long.")
    return cleaned


def hash_token(token: str) -> str:
    """Return the SHA-256 hex digest stored in ``Subscriber.token_hash``."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _hmac_token(secret: str, purpose: str, subscriber_id: int, email: str) -> str:
    msg = f"karu-newsletter:{purpose}:{subscriber_id}:{normalize_email(email)}".encode()
    return hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def _matches_hmac_token(purpose: str, subscriber_id: int, email: str, raw_token: str) -> bool:
    app = require_app("karu_contrib.newsletter")
    keys = (app.config.app.key, *app.config.app.previous_keys)
    return any(
        secrets.compare_digest(
            _hmac_token(key.get_secret_value(), purpose, subscriber_id, email),
            raw_token,
        )
        for key in keys
    )


def unsubscribe_token(subscriber_id: int, email: str) -> str:
    """Derive a stable per-subscriber unsubscribe token via HMAC-SHA256."""
    app = require_app("karu_contrib.newsletter")
    return _hmac_token(app.config.app.key.get_secret_value(), "unsubscribe", subscriber_id, email)


def preferences_token(subscriber_id: int, email: str) -> str:
    """Derive a stable per-subscriber preference-center token via HMAC-SHA256."""
    app = require_app("karu_contrib.newsletter")
    return _hmac_token(app.config.app.key.get_secret_value(), "preferences", subscriber_id, email)


def confirmation_url(subscriber_id: int, raw_token: str) -> str:
    """Build a 48-hour signed confirmation URL for ``subscriber_id``."""
    app = require_app("karu_contrib.newsletter")
    return app.urls.temporary_signed_route(
        "newsletter.public.confirm",
        CONFIRM_TTL,
        subscriber_id,
        token=raw_token,
    )


def unsubscribe_url(subscriber_id: int, email: str) -> str:
    """Build a signed unsubscribe URL for ``subscriber_id``."""
    app = require_app("karu_contrib.newsletter")
    return app.urls.signed_route(
        "newsletter.public.unsubscribe",
        subscriber_id,
        token=unsubscribe_token(subscriber_id, email),
    )


def preferences_url(subscriber_id: int, email: str) -> str:
    """Build a signed preference-center URL for ``subscriber_id``."""
    app = require_app("karu_contrib.newsletter")
    return app.urls.signed_route(
        "newsletter.public.preferences",
        subscriber_id,
        token=preferences_token(subscriber_id, email),
    )


async def _maybe_send_welcome(sub: Subscriber, list_ids: Sequence[int]) -> None:
    """Queue an automated welcome email if a list or package configures one."""
    target_list: NewsletterList | None = None
    if list_ids:
        async with db.session(read_only=True) as session:
            lists = list(
                (
                    await session.scalars(
                        sa.select(NewsletterList).where(NewsletterList.id.in_(list(list_ids)))
                    )
                ).all()
            )
        for lst in lists:
            if lst.welcome_subject and lst.welcome_markdown.strip():
                target_list = lst
                break
    await send_welcome_email(
        sub,
        unsub_link=unsubscribe_url(sub.id, sub.email),
        prefs_link=preferences_url(sub.id, sub.email),
        target_list=target_list,
    )


async def subscribe(
    email: str,
    name: str = "",
    *,
    list_slugs: Sequence[str] | None = None,
    public_only: bool = True,
    source: str = "",
    tags: Sequence[str] | None = None,
) -> Subscriber:
    """Subscribe ``email`` with double opt-in (or immediate confirmation if disabled).

    Existing confirmed subscribers receive no duplicate confirmation email (anti-enumeration),
    though any newly requested public lists are attached. Suppressed (bounced/complained)
    addresses are never re-mailed automatically.
    """
    settings = services_of(Settings)
    clean_email = clean_address(email)
    clean_name = name.replace("\x00", "").strip()[:160]
    clean_source = source.replace("\x00", "").strip()[:160]
    clean_tags = normalize_tags(tags or ())
    target_list_ids = await resolve_list_ids(list_slugs, public_only=public_only)

    sub = await _find_or_add_subscriber(clean_email, clean_name)
    if sub.is_suppressed:
        return sub
    if target_list_ids:
        await add_subscriber_to_lists(sub.id, target_list_ids)

    if sub.is_confirmed:
        return sub
    if settings.require_double_opt_in and not await _may_mail_confirmation(clean_email):
        return sub

    raw_token = secrets.token_urlsafe(32)
    async with db.session() as session:
        current = await session.get(Subscriber, sub.id, with_for_update=True)
        if current is None or current.is_confirmed or current.is_suppressed:
            return current or sub
        current.name = clean_name or current.name
        if clean_source and not current.source:
            current.source = clean_source
        if clean_tags:
            current.tags = normalize_tags([*(current.tags or ()), *clean_tags])
        current.token_hash = hash_token(raw_token)
        current.unsubscribed_at = None
        if settings.require_double_opt_in:
            current.status = "pending"
        else:
            current.status = "confirmed"
            current.confirmed_at = dates.now()
        await session.flush()

    if settings.require_double_opt_in:
        await _queue_confirmation_email(current.id, clean_email, raw_token)
    else:
        await emit(SubscriberConfirmed(subscriber_id=current.id, email=clean_email))
        await _maybe_send_welcome(current, target_list_ids)
    return current


async def _find_or_add_subscriber(email: str, name: str) -> Subscriber:
    by_email = sa.select(Subscriber).where(Subscriber.email == email)
    try:
        async with db.session() as session:
            sub = (await session.scalars(by_email)).first()
            if sub is None:
                sub = Subscriber(email=email, name=name)
                session.add(sub)
                await session.flush()
            return sub
    except UniqueViolationError:
        async with db.session() as session:
            return (await session.scalars(by_email)).one()


async def _may_mail_confirmation(email: str) -> bool:
    app = require_app("karu_contrib.newsletter")
    key = f"karu-newsletter-confirm:{hash_token(email)}"
    return (await app.rate_limiter.attempt(key, CONFIRM_MAILS_PER_DAY, 86_400)).allowed


async def _queue_confirmation_email(subscriber_id: int, email_addr: str, raw_token: str) -> None:
    app = require_app("karu_contrib.newsletter")
    settings = services_of(Settings)
    link = confirmation_url(subscriber_id, raw_token)
    site_name = settings.site_name(app)
    subject = _("Confirm your subscription to {site}").format(site=site_name)
    text_body = _(
        "Thanks for signing up to {site}.\n\nConfirm your subscription here:\n{link}\n\n"
        "If you did not request this, you can safely ignore this email."
    ).format(site=site_name, link=link)
    mail = (
        Email()
        .subject(subject)
        .text(text_body)
        .view(
            "newsletter::mail/confirm",
            {
                "site_name": site_name,
                "confirm_url": link,
                "notice": partial(notice_html, brand=settings.brand_of(app)),
            },
        )
    )
    apply_sender(mail, settings)
    await app.mail.to(email_addr).queue(mail)


async def confirm_subscriber(subscriber_id: int, raw_token: str) -> Subscriber | None:
    """Confirm a pending subscriber if ``raw_token`` matches its stored hash."""
    if not raw_token:
        return None
    candidate = hash_token(raw_token)
    now = dates.now()
    emitted: SubscriberConfirmed | None = None

    async with db.session() as session:
        sub = await session.get(Subscriber, subscriber_id, with_for_update=True)
        if (
            sub is None
            or not sub.token_hash
            or sub.status in ("unsubscribed", "bounced", "complained")
        ):
            return None
        if not secrets.compare_digest(sub.token_hash, candidate):
            return None
        if sub.status == "pending":
            sub.status = "confirmed"
            sub.confirmed_at = now
            sub.unsubscribed_at = None
            await session.flush()
            emitted = SubscriberConfirmed(subscriber_id=sub.id, email=sub.email)

    if emitted is not None:
        await emit(emitted)
        list_ids = await subscriber_list_ids(sub.id)
        await _maybe_send_welcome(sub, list_ids)
    return sub


async def unsubscribe_subscriber(subscriber_id: int, raw_token: str) -> Subscriber | None:
    """Unsubscribe a subscriber if ``raw_token`` matches its derived unsubscribe token."""
    if not raw_token:
        return None
    now = dates.now()
    emitted: SubscriberUnsubscribed | None = None

    async with db.session() as session:
        sub = await session.get(Subscriber, subscriber_id, with_for_update=True)
        if sub is None:
            return None
        if not _matches_hmac_token("unsubscribe", sub.id, sub.email, raw_token):
            return None
        if sub.status != "unsubscribed":
            sub.status = "unsubscribed"
            sub.unsubscribed_at = now
            sub.token_hash = ""
            await session.flush()
            emitted = SubscriberUnsubscribed(subscriber_id=sub.id, email=sub.email)

    if emitted is not None:
        await emit(emitted)
    return sub


async def verify_preferences_subscriber(subscriber_id: int, raw_token: str) -> Subscriber | None:
    """Return the subscriber if ``raw_token`` matches its preferences token, else ``None``."""
    if not raw_token:
        return None
    async with db.session(read_only=True) as session:
        sub = await session.get(Subscriber, subscriber_id)
        if sub is None:
            return None
        if not _matches_hmac_token("preferences", sub.id, sub.email, raw_token):
            return None
        return sub


async def update_subscriber_preferences(
    subscriber_id: int,
    raw_token: str,
    *,
    name: str | None = None,
    list_ids: Sequence[int] | None = None,
) -> Subscriber | None:
    """Update a subscriber's display name and public list memberships via preferences token."""
    sub = await verify_preferences_subscriber(subscriber_id, raw_token)
    if sub is None:
        return None

    async with db.session() as session:
        current = await session.get(Subscriber, subscriber_id, with_for_update=True)
        if current is None:
            return None
        if name is not None:
            current.name = name.replace("\x00", "").strip()[:160]
        await session.flush()
        email = current.email

    final_lists: list[int] = []
    if list_ids is not None:
        final_lists = await set_subscriber_lists(subscriber_id, list_ids, public_only=True)

    await emit(
        SubscriberPreferencesUpdated(
            subscriber_id=subscriber_id,
            email=email,
            list_ids=tuple(final_lists),
        )
    )
    async with db.session(read_only=True) as session:
        return await session.get(Subscriber, subscriber_id)


async def count_confirmed(list_id: int | None = None) -> int:
    """Return how many confirmed subscribers an issue targeting ``list_id`` would reach."""
    stmt = sa.select(sa.func.count(sa.distinct(Subscriber.id))).where(
        Subscriber.status == "confirmed"
    )
    if list_id is not None:
        stmt = stmt.join(ListMembership, ListMembership.subscriber_id == Subscriber.id).where(
            ListMembership.list_id == list_id
        )
    async with db.session(read_only=True) as session:
        count = await session.scalar(stmt)
    return int(count or 0)


async def unique_issue_slug(raw: str, *, exclude_id: int | None = None) -> str:
    """Generate a unique slug for ``NewsletterIssue``."""
    base = clean_slug(raw, limit=160) or "issue"
    async with db.session(read_only=True) as session:
        candidate = base
        suffix = 2
        while True:
            stmt = sa.select(NewsletterIssue.id).where(NewsletterIssue.slug == candidate)
            if exclude_id is not None:
                stmt = stmt.where(NewsletterIssue.id != exclude_id)
            if (await session.scalar(stmt)) is None:
                return candidate
            candidate = f"{base}-{suffix}"
            suffix += 1


async def create_issue(
    *,
    subject: str,
    body_markdown: str = "",
    preview_text: str = "",
    body_format: str = "markdown",
    blocks: list[dict[str, Any]] | None = None,
    list_id: int | None = None,
    segment_filter: str = "all",
    locale: str | None = None,
    is_public: bool = True,
    is_template: bool = False,
    author_id: str | None = None,
    source_ref: str | None = None,
    slug: str | None = None,
) -> NewsletterIssue:
    """Create a draft ``NewsletterIssue`` programmatically (used by Studio and integrations)."""
    clean_subject = subject.strip()[:255]
    if not clean_subject:
        raise ValueError("Newsletter issue subject is required.")
    settings = services_of(Settings)
    issue_slug = await unique_issue_slug(slug or clean_subject)
    async with db.session() as session:
        issue = NewsletterIssue(
            subject=clean_subject,
            slug=issue_slug,
            preview_text=preview_text.strip()[:300],
            body_format="blocks" if body_format == "blocks" else "markdown",
            body_markdown=body_markdown,
            blocks=blocks or [],
            list_id=list_id,
            segment_filter=(segment_filter or "all").strip()[:120] or "all",
            locale=(locale or settings.default_locale).strip().lower(),
            is_public=is_public,
            is_template=is_template,
            status="draft",
            author_id=author_id,
            source_ref=source_ref,
        )
        session.add(issue)
        await session.flush()
        await session.refresh(issue)
        return issue


async def duplicate_issue(
    issue_id: int,
    *,
    as_template: bool = False,
    author_id: str | None = None,
) -> NewsletterIssue:
    """Clone an existing issue into a new draft (or reusable template)."""
    source = await find_issue(issue_id)
    suffix = " (Template)" if as_template else " (Copy)"
    subject = f"{source.subject[: 255 - len(suffix)]}{suffix}"
    return await create_issue(
        subject=subject,
        preview_text=source.preview_text,
        body_format=source.body_format,
        body_markdown=source.body_markdown,
        blocks=list(source.blocks or []),
        list_id=source.list_id,
        segment_filter=source.segment_filter,
        locale=source.locale,
        is_public=source.is_public,
        is_template=as_template,
        author_id=author_id or source.author_id,
    )


async def find_issue(issue_id: int) -> NewsletterIssue:
    """Return the issue, or raise ``NotFoundError``."""
    async with db.session(read_only=True) as session:
        issue = await session.get(NewsletterIssue, issue_id)
    if issue is None:
        raise NotFoundError(_("Newsletter issue not found."))
    return issue


async def schedule_issue(issue_id: int, scheduled_at: datetime) -> NewsletterIssue:
    """Schedule a draft (or already scheduled) issue for future delivery."""
    async with db.session() as session:
        issue = await session.get(NewsletterIssue, issue_id, with_for_update=True)
        if issue is None:
            raise LookupError(f"Newsletter issue {issue_id} not found.")
        if issue.status not in ("draft", "scheduled"):
            raise ValueError(f"Newsletter issue {issue_id} is already {issue.status}.")
        issue.status = "scheduled"
        issue.scheduled_at = scheduled_at
        await session.flush()
        await session.refresh(issue)
        return issue


async def unschedule_issue(issue_id: int) -> NewsletterIssue:
    """Cancel a scheduled issue and return it to ``draft``."""
    async with db.session() as session:
        issue = await session.get(NewsletterIssue, issue_id, with_for_update=True)
        if issue is None:
            raise LookupError(f"Newsletter issue {issue_id} not found.")
        if issue.status != "scheduled":
            raise ValueError(f"Newsletter issue {issue_id} is not scheduled.")
        issue.status = "draft"
        issue.scheduled_at = None
        await session.flush()
        await session.refresh(issue)
        return issue


async def pause_issue(issue_id: int) -> NewsletterIssue:
    """Pause an in-flight ``sending`` issue so queued batches stop until resumed."""
    async with db.session() as session:
        issue = await session.get(NewsletterIssue, issue_id, with_for_update=True)
        if issue is None:
            raise LookupError(f"Newsletter issue {issue_id} not found.")
        if issue.status != "sending":
            raise ValueError(f"Newsletter issue {issue_id} is not currently sending.")
        issue.status = "paused"
        issue.paused_at = dates.now()
        await session.flush()
        await session.refresh(issue)
        return issue


async def resume_issue(issue_id: int) -> NewsletterIssue:
    """Resume a ``paused`` issue and re-dispatch ``send_newsletter_issue``."""
    async with db.session() as session:
        issue = await session.get(NewsletterIssue, issue_id, with_for_update=True)
        if issue is None:
            raise LookupError(f"Newsletter issue {issue_id} not found.")
        if issue.status != "paused":
            raise ValueError(f"Newsletter issue {issue_id} is not paused.")
        issue.status = "sending"
        issue.paused_at = None
        await session.flush()
        await session.refresh(issue)
    await require_app("karu_contrib.newsletter").queue.dispatch(
        send_newsletter_issue(issue_id=issue_id)
    )
    return issue


async def retry_failed_deliveries(issue_id: int) -> int:
    """Re-queue failed deliveries for ``issue_id`` and dispatch ``send_newsletter_issue``."""
    async with db.session() as session:
        issue = await session.get(NewsletterIssue, issue_id, with_for_update=True)
        if issue is None:
            raise LookupError(f"Newsletter issue {issue_id} not found.")
        if issue.status not in ("sent", "paused", "sending"):
            raise ValueError(f"Newsletter issue {issue_id} has not been sent yet.")
        requeued = await session.execute(
            sa.update(NewsletterDelivery)
            .where(
                NewsletterDelivery.issue_id == issue_id,
                NewsletterDelivery.status == "failed",
            )
            .values(status="queued", attempts=0, next_attempt_at=None, error="")
        )
        count = int(getattr(requeued, "rowcount", 0) or 0)
        if count == 0:
            return 0
        issue.status = "sending"
        issue.paused_at = None
        issue.failed_count = 0
        await session.flush()

    await require_app("karu_contrib.newsletter").queue.dispatch(
        send_newsletter_issue(issue_id=issue_id)
    )
    return count


async def dispatch_issue(issue_id: int) -> int:
    """Queue a draft or scheduled newsletter issue for delivery.

    Atomically transitions ``status`` to ``sending`` so concurrent dispatches cannot double-send.
    Returns the queued recipient count.
    """
    async with db.session() as session:
        claimed = await session.execute(
            sa.update(NewsletterIssue)
            .where(
                NewsletterIssue.id == issue_id,
                NewsletterIssue.status.in_(("draft", "scheduled")),
                NewsletterIssue.is_template.is_(False),
            )
            .values(status="sending")
        )
        if (getattr(claimed, "rowcount", 0) or 0) == 0:
            existing = await session.get(NewsletterIssue, issue_id)
            if existing is None:
                raise LookupError(f"Newsletter issue {issue_id} not found.")
            if existing.is_template:
                raise ValueError(
                    f"Newsletter issue {issue_id} is a reusable template; duplicate it to send."
                )
            raise ValueError(f"Newsletter issue {issue_id} is already {existing.status}.")

        issue = await session.get(NewsletterIssue, issue_id)
        target_list_id = issue.list_id if issue is not None else None
        segment_filter = issue.segment_filter if issue is not None else "all"

        subscribers = await filter_subscribers_for_issue(
            session,
            list_id=target_list_id,
            segment_filter=segment_filter,
        )
        for sub in subscribers:
            session.add(
                NewsletterDelivery(
                    issue_id=issue_id,
                    subscriber_id=sub.id,
                    email=sub.email,
                    status="queued",
                )
            )
        count = len(subscribers)
        update_values: dict[str, Any] = {"recipient_count": count}
        if count == 0:
            update_values["status"] = "sent"
            update_values["sent_at"] = dates.now()
        await session.execute(
            sa.update(NewsletterIssue).where(NewsletterIssue.id == issue_id).values(**update_values)
        )
        await session.flush()

    if count > 0:
        try:
            await require_app("karu_contrib.newsletter").queue.dispatch(
                send_newsletter_issue(issue_id=issue_id)
            )
        except BaseException:
            async with db.session() as session:
                non_queued = int(
                    (
                        await session.scalar(
                            sa.select(sa.func.count(NewsletterDelivery.id)).where(
                                NewsletterDelivery.issue_id == issue_id,
                                NewsletterDelivery.status != "queued",
                            )
                        )
                    )
                    or 0
                )
                if non_queued == 0:
                    await session.execute(
                        sa.delete(NewsletterDelivery).where(
                            NewsletterDelivery.issue_id == issue_id,
                            NewsletterDelivery.status == "queued",
                        )
                    )
                    await session.execute(
                        sa.update(NewsletterIssue)
                        .where(
                            NewsletterIssue.id == issue_id,
                            NewsletterIssue.status == "sending",
                        )
                        .values(status="draft", recipient_count=0)
                    )
                    await session.flush()
            raise
    return count


@job(
    name="newsletter.send_issue",
    tries=5,
    backoff=(1.0, 5.0, 30.0, 120.0),
    timeout=_JOB_TIMEOUT.total_seconds(),
)
async def send_newsletter_issue(issue_id: int) -> None:
    """Deliver queued recipients of ``issue_id`` within configured SMTP ``DeliveryLimits``."""
    app = require_app("karu_contrib.newsletter")
    limits = services_of(Settings).delivery_limits
    inline = app.queue.runs_inline()
    stop_at = None if inline else time.monotonic() + _RUN_SECONDS

    db.current().use_writer()
    async with db.session(read_only=True) as session:
        issue = await session.get(NewsletterIssue, issue_id)
        if issue is None or issue.status != "sending":
            return
        target_list = (
            await session.get(NewsletterList, issue.list_id) if issue.list_id is not None else None
        )
        subject = subject_line(issue)
        issue_mail = await issue_mails(issue, target_list=target_list)

    def build_mail(
        unsub_link: str,
        prefs_link: str,
        delivery_id: int,
        subscriber: Subscriber,
    ) -> Email:
        return (
            issue_mail(unsub_link, prefs_link, delivery_id, subscriber)
            .header("List-Unsubscribe", f"<{unsub_link}>")
            .header("List-Unsubscribe-Post", "List-Unsubscribe=One-Click")
        )

    await _fail_abandoned(issue_id)
    throttled_delay = await _deliver_queued(issue_id, build_mail, stop_at, limits, inline=inline)

    async with db.session(read_only=True) as session:
        current_status = await session.scalar(
            sa.select(NewsletterIssue.status).where(NewsletterIssue.id == issue_id)
        )
    if current_status != "sending":
        await _update_issue(issue_id)
        return

    counts = await _update_issue(issue_id)
    if counts["queued"] or counts["sending"]:
        if not inline:
            delay: float | None
            if throttled_delay is not None:
                delay = throttled_delay
            elif counts["queued"]:
                soonest = await _soonest_queued_delay(issue_id)
                if soonest is not None:
                    delay = soonest
                else:
                    delay = limits.batch_pause_seconds if limits.batch_pause_seconds > 0 else None
            else:
                delay = _ABANDONED_AFTER.total_seconds() + 1
            await app.queue.dispatch(send_newsletter_issue(issue_id=issue_id), delay=delay)
    elif counts["finished_now"]:
        await emit(
            NewsletterSent(
                issue_id=issue_id,
                subject=subject,
                sent_count=counts["sent"],
                failed_count=counts["failed"],
            )
        )


async def _deliver_queued(
    issue_id: int,
    build_mail: Callable[[str, str, int, Subscriber], Email],
    stop_at: float | None,
    limits: DeliveryLimits,
    *,
    inline: bool,
) -> float | None:
    """Deliver ready recipients up to ``batch_size`` / ``stop_at`` / quota windows.

    Returns ``retry_after`` seconds if a provider rate-limit window was exhausted, else ``None``.
    """
    processed = 0
    while True:
        async with db.session(read_only=True) as session:
            issue_status = await session.scalar(
                sa.select(NewsletterIssue.status).where(NewsletterIssue.id == issue_id)
            )
            if issue_status != "sending":
                return None
            now = dates.now()
            batch = (
                sa.select(NewsletterDelivery.id)
                .where(
                    NewsletterDelivery.issue_id == issue_id,
                    NewsletterDelivery.status == "queued",
                    sa.or_(
                        NewsletterDelivery.next_attempt_at.is_(None),
                        NewsletterDelivery.next_attempt_at <= now,
                    ),
                )
                .order_by(NewsletterDelivery.id)
                .limit(min(100, limits.batch_size))
            )
            ids = list((await session.scalars(batch)).all())
        if not ids:
            return None
        for delivery_id in ids:
            retry_after = await acquire_send_slot(limits)
            if retry_after is not None:
                return retry_after
            await _deliver(delivery_id, build_mail, limits)
            processed += 1
            if not inline and processed >= limits.batch_size:
                return None
            if stop_at is not None and time.monotonic() >= stop_at:
                return None
            if limits.delay_between_emails > 0:
                await asyncio.sleep(limits.delay_between_emails)


async def _deliver(
    delivery_id: int,
    build_mail: Callable[[str, str, int, Subscriber], Email],
    limits: DeliveryLimits,
) -> None:
    now = dates.now()
    async with db.session() as session:
        claim = await session.execute(
            sa.update(NewsletterDelivery)
            .where(
                NewsletterDelivery.id == delivery_id,
                NewsletterDelivery.status == "queued",
                sa.or_(
                    NewsletterDelivery.next_attempt_at.is_(None),
                    NewsletterDelivery.next_attempt_at <= now,
                ),
            )
            .values(status="sending", attempts=NewsletterDelivery.attempts + 1)
        )
        if (getattr(claim, "rowcount", 0) or 0) == 0:
            return
        delivery = await session.get(NewsletterDelivery, delivery_id)
        if delivery is None:
            return
        sub = await session.get(Subscriber, delivery.subscriber_id)
        if sub is None or sub.status != "confirmed":
            delivery.status = "failed"
            delivery.error = "Subscriber is no longer confirmed."
            await session.flush()
            return
        attempt_num = int(delivery.attempts or 1)
        recipient_email = delivery.email
        unsub_link = unsubscribe_url(sub.id, sub.email)
        prefs_link = preferences_url(sub.id, sub.email)
        mail = build_mail(unsub_link, prefs_link, delivery_id, sub)

    try:
        async with asyncio.timeout(_MAIL_SECONDS):
            await require_app("karu_contrib.newsletter").mail.to(recipient_email).send(mail)
    except asyncio.CancelledError:
        await _settle(delivery_id, "failed", error="Cancelled during delivery.")
        raise
    except Exception as exc:
        error = str(exc)[:500] or type(exc).__name__
        is_transient, explicit_retry = classify_delivery_error(exc)
        if is_transient and attempt_num < limits.max_retries:
            delay = next_retry_delay(attempt_num, limits, explicit_retry)
            note = f"Deferred (attempt {attempt_num}/{limits.max_retries}): {error}"[:500]
            await _defer(delivery_id, dates.now() + timedelta(seconds=delay), note)
        else:
            await _settle(delivery_id, "failed", error=error)
            if is_hard_bounce_error(exc):
                await record_bounce(recipient_email, reason=error)
    else:
        await _settle(delivery_id, "sent")


async def _settle(delivery_id: int, status: str, error: str = "") -> None:
    sent_at = dates.now() if status == "sent" else None
    async with db.session() as session:
        await session.execute(
            sa.update(NewsletterDelivery)
            .where(NewsletterDelivery.id == delivery_id, NewsletterDelivery.status == "sending")
            .values(status=status, error=error, sent_at=sent_at, next_attempt_at=None)
        )


async def _defer(delivery_id: int, next_attempt_at: datetime, error: str) -> None:
    """Return a transiently throttled delivery to ``queued`` for a future retry."""
    async with db.session() as session:
        await session.execute(
            sa.update(NewsletterDelivery)
            .where(NewsletterDelivery.id == delivery_id, NewsletterDelivery.status == "sending")
            .values(status="queued", next_attempt_at=next_attempt_at, error=error)
        )


async def _soonest_queued_delay(issue_id: int) -> float | None:
    """Return seconds until the soonest deferred delivery is ready, or ``None`` if ready now."""
    now = dates.now()
    async with db.session(read_only=True) as session:
        ready_now = await session.scalar(
            sa.select(NewsletterDelivery.id)
            .where(
                NewsletterDelivery.issue_id == issue_id,
                NewsletterDelivery.status == "queued",
                sa.or_(
                    NewsletterDelivery.next_attempt_at.is_(None),
                    NewsletterDelivery.next_attempt_at <= now,
                ),
            )
            .limit(1)
        )
        if ready_now is not None:
            return None
        next_at = await session.scalar(
            sa.select(sa.func.min(NewsletterDelivery.next_attempt_at)).where(
                NewsletterDelivery.issue_id == issue_id,
                NewsletterDelivery.status == "queued",
                NewsletterDelivery.next_attempt_at.is_not(None),
            )
        )
    if next_at is None:
        return None
    return max(1.0, (next_at - now).total_seconds())


async def _fail_abandoned(issue_id: int) -> None:
    async with db.session() as session:
        await session.execute(
            sa.update(NewsletterDelivery)
            .where(
                NewsletterDelivery.issue_id == issue_id,
                NewsletterDelivery.status == "sending",
                NewsletterDelivery.updated_at <= dates.now() - _ABANDONED_AFTER,
            )
            .values(status="failed", error="Interrupted during delivery.")
        )


async def _update_issue(issue_id: int) -> Counter[str]:
    async with db.session() as session:
        rows = await session.execute(
            sa.select(NewsletterDelivery.status, sa.func.count(NewsletterDelivery.id))
            .where(NewsletterDelivery.issue_id == issue_id)
            .group_by(NewsletterDelivery.status)
        )
        counts: Counter[str] = Counter({status: int(count) for status, count in rows.all()})
        values: dict[str, Any] = {"sent_count": counts["sent"], "failed_count": counts["failed"]}
        done = not (counts["queued"] or counts["sending"])
        if done:
            values |= {"status": "sent", "sent_at": dates.now()}
        updated = await session.execute(
            sa.update(NewsletterIssue)
            .where(NewsletterIssue.id == issue_id, NewsletterIssue.status == "sending")
            .values(**values)
        )
        if done:
            counts["finished_now"] = getattr(updated, "rowcount", 0) or 0
    return counts


@dataclass(frozen=True, slots=True)
class IssueMetrics:
    """Delivery and engagement metrics for a newsletter issue."""

    recipient_count: int
    sent_count: int
    failed_count: int
    queued_count: int
    open_count: int
    unique_open_count: int
    open_rate: float
    click_count: int
    unique_click_count: int
    click_rate: float
    top_links: tuple[tuple[str, int], ...]
    recent_failures: tuple[tuple[str, str], ...]


async def issue_metrics(issue_id: int) -> IssueMetrics:
    """Compute delivery, open, click, and failure metrics for ``issue_id``."""
    async with db.session(read_only=True) as session:
        issue = await session.get(NewsletterIssue, issue_id)
        if issue is None:
            raise NotFoundError(_("Newsletter issue not found."))
        queued_count = int(
            (
                await session.scalar(
                    sa.select(sa.func.count(NewsletterDelivery.id)).where(
                        NewsletterDelivery.issue_id == issue_id,
                        NewsletterDelivery.status.in_(("queued", "sending")),
                    )
                )
            )
            or 0
        )
        link_rows = (
            await session.execute(
                sa.select(NewsletterClick.url, sa.func.count(NewsletterClick.id))
                .where(NewsletterClick.issue_id == issue_id)
                .group_by(NewsletterClick.url)
                .order_by(sa.func.count(NewsletterClick.id).desc())
                .limit(20)
            )
        ).all()
        fail_rows = (
            await session.execute(
                sa.select(NewsletterDelivery.email, NewsletterDelivery.error)
                .where(
                    NewsletterDelivery.issue_id == issue_id,
                    NewsletterDelivery.status == "failed",
                )
                .order_by(NewsletterDelivery.updated_at.desc())
                .limit(20)
            )
        ).all()

    denom = issue.sent_count or 0
    open_rate = (issue.unique_open_count / denom * 100.0) if denom else 0.0
    click_rate = (issue.unique_click_count / denom * 100.0) if denom else 0.0
    return IssueMetrics(
        recipient_count=issue.recipient_count,
        sent_count=issue.sent_count,
        failed_count=issue.failed_count,
        queued_count=queued_count,
        open_count=issue.open_count,
        unique_open_count=issue.unique_open_count,
        open_rate=round(open_rate, 1),
        click_count=issue.click_count,
        unique_click_count=issue.unique_click_count,
        click_rate=round(click_rate, 1),
        top_links=tuple((str(url), int(cnt)) for url, cnt in link_rows),
        recent_failures=tuple((str(email), str(err)) for email, err in fail_rows),
    )
