"""SQLAlchemy models for ``karu-content``. Uses its own Base so it coexists with any app."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Self

import sqlalchemy as sa
from karu import orm
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(orm.Model, DeclarativeBase):
    """The base class of ``karu-content``'s models."""


class ContentEntry(orm.Timestamps, Base):
    """A published or draft item belonging to a configured ``Collection``."""

    __tablename__ = "content_entries"

    id: Mapped[int] = mapped_column(primary_key=True, init=False)
    collection_slug: Mapped[str]
    title: Mapped[str]
    slug: Mapped[str]
    locale: Mapped[str] = mapped_column(default="en")
    summary: Mapped[str] = mapped_column(default="")
    body_format: Mapped[str] = mapped_column(default="markdown")
    body_markdown: Mapped[str] = mapped_column(default="")
    blocks: Mapped[list[dict[str, Any]]] = mapped_column(orm.Json, default_factory=list)
    fields: Mapped[dict[str, Any]] = mapped_column(orm.Json, default_factory=dict)
    cover_image: Mapped[str] = mapped_column(default="")
    status: Mapped[str] = mapped_column(default="draft")
    published_at: Mapped[datetime | None] = mapped_column(orm.UtcDateTime, default=None)
    publish_at: Mapped[datetime | None] = mapped_column(orm.UtcDateTime, default=None)
    source_path: Mapped[str | None] = mapped_column(default=None)
    source_hash: Mapped[str | None] = mapped_column(default=None)
    author_id: Mapped[str | None] = mapped_column(default=None)
    author_name: Mapped[str] = mapped_column(default="")
    reading_minutes: Mapped[int] = mapped_column(default=1)

    @property
    def is_published(self) -> bool:
        """Return whether the entry is publicly visible."""
        return self.status == "published"

    @property
    def is_visual(self) -> bool:
        """Return whether the entry uses inline Page Builder blocks."""
        return self.body_format == "blocks"

    @classmethod
    def published(
        cls,
        *,
        collection_slug: str | None = None,
        locale: str | None = None,
    ) -> sa.Select[Self]:
        """Return a query scoped to publicly visible entries."""
        stmt = sa.select(cls).where(cls.status == "published")
        if collection_slug is not None:
            stmt = stmt.where(cls.collection_slug == collection_slug)
        if locale is not None:
            stmt = stmt.where(cls.locale == locale)
        return stmt


class ContentRedirect(orm.Timestamps, Base):
    """An address an entry was public at before its slug or language changed."""

    __tablename__ = "content_redirects"

    id: Mapped[int] = mapped_column(primary_key=True, init=False)
    collection_slug: Mapped[str]
    locale: Mapped[str]
    slug: Mapped[str]
    entry_id: Mapped[int]


class ContentTag(orm.Timestamps, Base):
    """A taxonomy tag shared across content collections."""

    __tablename__ = "content_tags"

    id: Mapped[int] = mapped_column(primary_key=True, init=False)
    name: Mapped[str]
    slug: Mapped[str]
    description: Mapped[str] = mapped_column(default="")


class ContentEntryTag(Base):
    """Join table linking entries to tags."""

    __tablename__ = "content_entry_tags"

    id: Mapped[int] = mapped_column(primary_key=True, init=False)
    entry_id: Mapped[int]
    tag_id: Mapped[int]


class ContentSnapshot(orm.Timestamps, Base):
    """A point-in-time snapshot of a ``ContentEntry`` for automatic backup and rollback."""

    __tablename__ = "content_entry_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True, init=False)
    collection_slug: Mapped[str]
    title: Mapped[str]
    slug: Mapped[str]
    locale: Mapped[str] = mapped_column(default="en")
    entry_id: Mapped[int | None] = mapped_column(default=None)
    batch_id: Mapped[str | None] = mapped_column(default=None)
    reason: Mapped[str] = mapped_column(default="manual")
    note: Mapped[str] = mapped_column(default="")
    summary: Mapped[str] = mapped_column(default="")
    body_format: Mapped[str] = mapped_column(default="markdown")
    body_markdown: Mapped[str] = mapped_column(default="")
    blocks: Mapped[list[dict[str, Any]]] = mapped_column(orm.Json, default_factory=list)
    fields: Mapped[dict[str, Any]] = mapped_column(orm.Json, default_factory=dict)
    tags: Mapped[list[str]] = mapped_column(orm.Json, default_factory=list)
    cover_image: Mapped[str] = mapped_column(default="")
    status: Mapped[str] = mapped_column(default="draft")
    published_at: Mapped[datetime | None] = mapped_column(orm.UtcDateTime, default=None)
    publish_at: Mapped[datetime | None] = mapped_column(orm.UtcDateTime, default=None)
    author_id: Mapped[str | None] = mapped_column(default=None)
    author_name: Mapped[str] = mapped_column(default="")
    reading_minutes: Mapped[int] = mapped_column(default=1)

    @property
    def is_visual(self) -> bool:
        """Return whether the snapshotted entry used inline Page Builder blocks."""
        return self.body_format == "blocks"
