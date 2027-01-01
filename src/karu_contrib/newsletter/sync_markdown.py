"""Sync and import newsletter issues authored as Markdown (``.md``) files with frontmatter.

Supports YAML (``---``) and TOML (``+++``) frontmatter with keys:
``subject`` (or ``title``), ``slug``, ``preview_text`` (or ``summary``), ``list``,
``locale``, ``is_public``, and ``scheduled_at``.
"""

from __future__ import annotations

import asyncio
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from karu import db, services_of

from karu_contrib.newsletter.engine import create_issue, schedule_issue
from karu_contrib.newsletter.lists import ensure_configured_lists
from karu_contrib.newsletter.models import NewsletterIssue, NewsletterList
from karu_contrib.newsletter.settings import Settings
from karu_contrib.newsletter.urls import clean_slug

__all__ = [
    "ParsedIssueMarkdown",
    "SyncReport",
    "import_issue_markdown",
    "parse_issue_markdown",
    "sync_markdown_dir",
]

_MAX_MD_BYTES = 2 * 1024 * 1024  # 2 MiB


@dataclass(frozen=True, slots=True)
class ParsedIssueMarkdown:
    """Frontmatter metadata and Markdown body parsed from a ``.md`` file."""

    subject: str
    slug: str
    preview_text: str
    body_markdown: str
    list_slug: str | None
    locale: str
    is_public: bool
    scheduled_at: datetime | None


@dataclass(frozen=True, slots=True)
class SyncReport:
    """Summary returned by ``sync_markdown_dir``."""

    created: int
    updated: int
    skipped: int
    pruned: int
    errors: tuple[str, ...]


def _parse_yaml_simple(block: str) -> dict[str, Any]:
    """Parse flat key: value YAML frontmatter without external YAML dependencies."""
    meta: dict[str, Any] = {}
    for raw_line in block.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, raw_val = line.split(":", 1)
        key = key.strip().lower()
        val = raw_val.strip()
        if not key:
            continue
        if (val.startswith('"') and val.endswith('"')) or (
            val.startswith("'") and val.endswith("'")
        ):
            meta[key] = val[1:-1]
        elif val.lower() in ("true", "yes"):
            meta[key] = True
        elif val.lower() in ("false", "no"):
            meta[key] = False
        elif val.lower() in ("null", "none", "~", ""):
            meta[key] = None
        else:
            meta[key] = val
    return meta


def _split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    normalized = text.replace("\r\n", "\n").lstrip("\ufeff")
    if normalized.startswith("---\n"):
        end = normalized.find("\n---", 4)
        if end != -1:
            fm = normalized[4:end]
            rest = normalized[end + 4 :]
            if rest.startswith("\n"):
                rest = rest[1:]
            return _parse_yaml_simple(fm), rest.strip()
    elif normalized.startswith("+++\n"):
        end = normalized.find("\n+++", 4)
        if end != -1:
            fm = normalized[4:end]
            rest = normalized[end + 4 :]
            if rest.startswith("\n"):
                rest = rest[1:]
            parsed = tomllib.loads(fm)
            return {k.lower(): v for k, v in parsed.items()}, rest.strip()
    return {}, normalized.strip()


def _parse_dt(raw: Any) -> datetime | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, datetime):
        return raw.astimezone(UTC) if raw.tzinfo else raw.replace(tzinfo=UTC)
    dt = datetime.fromisoformat(str(raw).strip())
    return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)


def parse_issue_markdown(
    raw: str | bytes,
    *,
    fallback_name: str = "issue",
    default_locale: str = "en",
) -> ParsedIssueMarkdown:
    """Parse a Markdown document with optional YAML/TOML frontmatter into issue metadata."""
    if isinstance(raw, bytes):
        if len(raw) > _MAX_MD_BYTES:
            raise ValueError("Markdown file exceeds the 2 MiB size limit.")
        text = raw.decode("utf-8-sig")
    else:
        if len(raw.encode("utf-8")) > _MAX_MD_BYTES:
            raise ValueError("Markdown input exceeds the 2 MiB size limit.")
        text = raw

    meta, body = _split_frontmatter(text)
    fallback_title = fallback_name.replace("-", " ").replace("_", " ").strip().title() or "Untitled"

    # If no subject/title in frontmatter, use first Markdown H1 if present
    subject = str(meta.get("subject") or meta.get("title") or "").strip()
    if not subject:
        for line in body.splitlines():
            stripped = line.strip()
            if stripped.startswith("# "):
                subject = stripped[2:].strip()
                break
    subject = (subject or fallback_title)[:255]

    slug_val = clean_slug(str(meta.get("slug") or fallback_name or subject), limit=160) or "issue"
    preview_text = str(meta.get("preview_text") or meta.get("summary") or "").strip()[:300]
    raw_list = meta.get("list")
    list_slug = str(raw_list).strip().lower() if raw_list else None
    locale = str(meta.get("locale") or default_locale).strip().lower() or default_locale
    raw_pub = meta.get("is_public")
    is_public = True if raw_pub is None else bool(raw_pub)
    scheduled_at = _parse_dt(meta.get("scheduled_at"))

    return ParsedIssueMarkdown(
        subject=subject,
        slug=slug_val,
        preview_text=preview_text,
        body_markdown=body,
        list_slug=list_slug,
        locale=locale,
        is_public=is_public,
        scheduled_at=scheduled_at,
    )


async def _resolve_list_id(list_slug: str | None) -> int | None:
    if not list_slug:
        return None
    await ensure_configured_lists()
    async with db.session(read_only=True) as session:
        return await session.scalar(
            sa.select(NewsletterList.id).where(NewsletterList.slug == list_slug)
        )


async def import_issue_markdown(
    raw: str | bytes,
    *,
    fallback_name: str = "issue",
    author_id: str | None = None,
    source_ref: str | None = None,
) -> NewsletterIssue:
    """Create a draft (or scheduled) ``NewsletterIssue`` from a Markdown file."""
    settings = services_of(Settings)
    parsed = parse_issue_markdown(
        raw,
        fallback_name=fallback_name,
        default_locale=settings.default_locale,
    )
    list_id = await _resolve_list_id(parsed.list_slug)
    issue = await create_issue(
        subject=parsed.subject,
        slug=parsed.slug,
        preview_text=parsed.preview_text,
        body_markdown=parsed.body_markdown,
        list_id=list_id,
        locale=parsed.locale,
        is_public=parsed.is_public,
        author_id=author_id,
        source_ref=source_ref,
    )
    if parsed.scheduled_at is not None:
        issue = await schedule_issue(issue.id, parsed.scheduled_at)
    return issue


def _scan_markdown_files(directory: Path) -> tuple[list[tuple[str, str, bytes]], list[str]]:
    root = directory.resolve()
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"Newsletter Markdown directory not found: {directory}")
    items: list[tuple[str, str, bytes]] = []
    errors: list[str] = []
    for path in sorted(root.rglob("*.md")):
        try:
            resolved = path.resolve()
            resolved.relative_to(root)
        except ValueError:
            errors.append(f"Skipped symlink outside directory: {path.name}")
            continue
        rel = resolved.relative_to(root).as_posix()
        try:
            raw_bytes = resolved.read_bytes()
        except OSError as exc:
            errors.append(f"{rel}: {exc}")
            continue
        items.append((rel, resolved.stem, raw_bytes))
    return items, errors


async def sync_markdown_dir(directory: Path, *, prune: bool = False) -> SyncReport:
    """Sync ``*.md`` files inside ``directory`` into ``newsletter_issues``.

    - Creates new draft/scheduled issues for new files.
    - Updates existing editable (``draft`` / ``scheduled``) issues matched by ``source_ref``.
    - Leaves ``sending`` and ``sent`` issues untouched (counted as ``skipped``).
    - With ``prune=True``, deletes ``draft`` issues whose source file was removed.
    """
    scanned, errors = await asyncio.to_thread(_scan_markdown_files, directory)
    settings = services_of(Settings)

    created = 0
    updated = 0
    skipped = 0
    pruned = 0
    seen_refs: set[str] = set()

    for rel, stem, raw_bytes in scanned:
        ref = f"md:{rel}"
        seen_refs.add(ref)

        try:
            parsed = parse_issue_markdown(
                raw_bytes,
                fallback_name=stem,
                default_locale=settings.default_locale,
            )
        except Exception as exc:
            errors.append(f"{rel}: {exc}")
            continue

        list_id = await _resolve_list_id(parsed.list_slug)

        async with db.session() as session:
            existing = (
                await session.scalars(
                    sa.select(NewsletterIssue).where(NewsletterIssue.source_ref == ref)
                )
            ).first()

        if existing is None:
            await import_issue_markdown(
                raw_bytes,
                fallback_name=stem,
                source_ref=ref,
            )
            created += 1
        elif not existing.is_editable:
            skipped += 1
        else:
            changed = (
                existing.subject != parsed.subject
                or existing.preview_text != parsed.preview_text
                or existing.body_markdown != parsed.body_markdown
                or existing.list_id != list_id
                or existing.locale != parsed.locale
                or existing.is_public != parsed.is_public
                or existing.scheduled_at != parsed.scheduled_at
            )
            if not changed:
                skipped += 1
                continue
            async with db.session() as session:
                current = await session.get(NewsletterIssue, existing.id, with_for_update=True)
                if current is None or not current.is_editable:
                    skipped += 1
                    continue
                current.subject = parsed.subject
                current.preview_text = parsed.preview_text
                current.body_format = "markdown"
                current.body_markdown = parsed.body_markdown
                current.list_id = list_id
                current.locale = parsed.locale
                current.is_public = parsed.is_public
                if parsed.scheduled_at is not None:
                    current.status = "scheduled"
                    current.scheduled_at = parsed.scheduled_at
                else:
                    current.status = "draft"
                    current.scheduled_at = None
                await session.flush()
            updated += 1

    if prune:
        async with db.session() as session:
            synced_drafts = list(
                (
                    await session.scalars(
                        sa.select(NewsletterIssue).where(
                            NewsletterIssue.source_ref.like("md:%"),
                            NewsletterIssue.status == "draft",
                        )
                    )
                ).all()
            )
            for issue in synced_drafts:
                if issue.source_ref not in seen_refs:
                    await session.delete(issue)
                    pruned += 1
            await session.flush()

    return SyncReport(
        created=created,
        updated=updated,
        skipped=skipped,
        pruned=pruned,
        errors=tuple(errors),
    )
