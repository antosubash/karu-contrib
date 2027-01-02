"""SQLAlchemy models for ``karu_contrib.newsletter``. Uses its own Base to coexist with any app."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from karu import orm
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(orm.Model, DeclarativeBase):
    """The base class of ``karu_contrib.newsletter``'s models."""


class NewsletterList(orm.Timestamps, Base):
    """A newsletter topic or audience list that subscribers can opt into."""

    __tablename__ = "newsletter_lists"

    id: Mapped[int] = mapped_column(primary_key=True, init=False)
    slug: Mapped[str]
    name: Mapped[str]
    description: Mapped[str] = mapped_column(default="")
    is_default: Mapped[bool] = mapped_column(default=False)
    is_public: Mapped[bool] = mapped_column(default=True)
    sort_order: Mapped[int] = mapped_column(default=0)
    from_name: Mapped[str] = mapped_column(default="")
    from_email: Mapped[str] = mapped_column(default="")
    reply_to: Mapped[str] = mapped_column(default="")
    welcome_subject: Mapped[str] = mapped_column(default="")
    welcome_markdown: Mapped[str] = mapped_column(default="")


class Subscriber(orm.Timestamps, Base):
    """A newsletter subscriber with double opt-in, tags, source, and suppression state."""

    __tablename__ = "newsletter_subscribers"

    id: Mapped[int] = mapped_column(primary_key=True, init=False)
    email: Mapped[str]
    name: Mapped[str] = mapped_column(default="")
    status: Mapped[str] = mapped_column(default="pending")
    token_hash: Mapped[str] = mapped_column(default="")
    confirmed_at: Mapped[datetime | None] = mapped_column(orm.UtcDateTime, default=None)
    unsubscribed_at: Mapped[datetime | None] = mapped_column(orm.UtcDateTime, default=None)
    suppressed_at: Mapped[datetime | None] = mapped_column(orm.UtcDateTime, default=None)
    suppression_reason: Mapped[str] = mapped_column(default="")
    tags: Mapped[list[str]] = mapped_column(orm.Json, default_factory=list)
    source: Mapped[str] = mapped_column(default="")
    custom_fields: Mapped[dict[str, str]] = mapped_column(orm.Json, default_factory=dict)

    @property
    def is_confirmed(self) -> bool:
        """Return whether this subscriber should receive newsletter issues."""
        return self.status == "confirmed"

    @property
    def is_suppressed(self) -> bool:
        """Return whether this subscriber is suppressed due to a bounce or complaint."""
        return self.status in ("bounced", "complained")


class ListMembership(orm.Timestamps, Base):
    """Join table linking subscribers to newsletter lists."""

    __tablename__ = "newsletter_list_memberships"

    id: Mapped[int] = mapped_column(primary_key=True, init=False)
    list_id: Mapped[int]
    subscriber_id: Mapped[int]


class NewsletterIssue(orm.Timestamps, Base):
    """A newsletter campaign, authored in Markdown or optional visual blocks."""

    __tablename__ = "newsletter_issues"

    id: Mapped[int] = mapped_column(primary_key=True, init=False)
    subject: Mapped[str]
    slug: Mapped[str]
    preview_text: Mapped[str] = mapped_column(default="")
    body_format: Mapped[str] = mapped_column(default="markdown")
    body_markdown: Mapped[str] = mapped_column(default="")
    blocks: Mapped[list[dict[str, Any]]] = mapped_column(orm.Json, default_factory=list)
    list_id: Mapped[int | None] = mapped_column(default=None)
    segment_filter: Mapped[str] = mapped_column(default="all")
    locale: Mapped[str] = mapped_column(default="en")
    is_public: Mapped[bool] = mapped_column(default=True)
    is_template: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(default="draft")
    scheduled_at: Mapped[datetime | None] = mapped_column(orm.UtcDateTime, default=None)
    paused_at: Mapped[datetime | None] = mapped_column(orm.UtcDateTime, default=None)
    sent_at: Mapped[datetime | None] = mapped_column(orm.UtcDateTime, default=None)
    recipient_count: Mapped[int] = mapped_column(default=0)
    sent_count: Mapped[int] = mapped_column(default=0)
    failed_count: Mapped[int] = mapped_column(default=0)
    open_count: Mapped[int] = mapped_column(default=0)
    unique_open_count: Mapped[int] = mapped_column(default=0)
    click_count: Mapped[int] = mapped_column(default=0)
    unique_click_count: Mapped[int] = mapped_column(default=0)
    author_id: Mapped[str | None] = mapped_column(default=None)
    source_ref: Mapped[str | None] = mapped_column(default=None)

    @property
    def is_visual(self) -> bool:
        """Return whether this issue uses inline Page Builder blocks."""
        return self.body_format == "blocks"

    @property
    def is_editable(self) -> bool:
        """Return whether the issue can still be edited before sending."""
        return self.status in ("draft", "scheduled")


class NewsletterDelivery(orm.Timestamps, Base):
    """Idempotent per-subscriber delivery and engagement tracking for a newsletter issue."""

    __tablename__ = "newsletter_deliveries"

    id: Mapped[int] = mapped_column(primary_key=True, init=False)
    issue_id: Mapped[int]
    subscriber_id: Mapped[int]
    email: Mapped[str]
    status: Mapped[str] = mapped_column(default="queued")
    attempts: Mapped[int] = mapped_column(default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(orm.UtcDateTime, default=None)
    sent_at: Mapped[datetime | None] = mapped_column(orm.UtcDateTime, default=None)
    opened_at: Mapped[datetime | None] = mapped_column(orm.UtcDateTime, default=None)
    open_count: Mapped[int] = mapped_column(default=0)
    clicked_at: Mapped[datetime | None] = mapped_column(orm.UtcDateTime, default=None)
    click_count: Mapped[int] = mapped_column(default=0)
    error: Mapped[str] = mapped_column(default="")


class NewsletterClick(orm.Timestamps, Base):
    """Per-link click event recorded for a newsletter delivery."""

    __tablename__ = "newsletter_clicks"

    id: Mapped[int] = mapped_column(primary_key=True, init=False)
    delivery_id: Mapped[int]
    issue_id: Mapped[int]
    url: Mapped[str]
    clicked_at: Mapped[datetime] = mapped_column(orm.UtcDateTime)
