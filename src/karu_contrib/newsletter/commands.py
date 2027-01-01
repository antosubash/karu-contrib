"""CLI commands registered by ``karu_contrib.newsletter``."""

from __future__ import annotations

from pathlib import Path

import click
import sqlalchemy as sa
from karu import db, services_of
from karu.console import ConsoleContext

from karu_contrib.newsletter.csv_io import import_subscribers_csv
from karu_contrib.newsletter.engine import dispatch_issue
from karu_contrib.newsletter.lists import list_all_lists, list_subscriber_counts, resolve_list_ids
from karu_contrib.newsletter.models import Subscriber
from karu_contrib.newsletter.scheduling import run_scheduled_issues
from karu_contrib.newsletter.settings import Settings
from karu_contrib.newsletter.sync_markdown import sync_markdown_dir

__all__ = [
    "ImportSubscribersCommand",
    "ListListsCommand",
    "ListSubscribersCommand",
    "ScheduleRunNewsletterCommand",
    "SendIssueCommand",
    "SyncNewsletterCommand",
]


class ListSubscribersCommand:
    """List newsletter subscribers."""

    name = "newsletter:subscribers"
    description = "List newsletter subscribers."
    params = (
        click.Option(
            ["--status"],
            default="",
            help="Filter by status (confirmed/pending/unsubscribed).",
        ),
    )

    async def handle(self, c: ConsoleContext) -> int:
        status = str(c.params.get("status") or "").strip()
        stmt = sa.select(Subscriber).order_by(Subscriber.created_at.desc())
        if status:
            stmt = stmt.where(Subscriber.status == status)
        async with db.session(read_only=True) as session:
            subs = list((await session.scalars(stmt)).all())
        if not subs:
            c.info("No subscribers found.")
            return 0
        rows = [(str(s.id), s.email, s.name, s.status) for s in subs]
        c.table(("ID", "Email", "Name", "Status"), rows)
        return 0


class ListListsCommand:
    """List newsletter audience lists and confirmed subscriber counts."""

    name = "newsletter:lists"
    description = "List newsletter lists and confirmed subscriber counts."

    async def handle(self, c: ConsoleContext) -> int:
        lists = await list_all_lists()
        counts = await list_subscriber_counts()
        if not lists:
            c.info("No lists configured.")
            return 0
        rows = [
            (
                lst.slug,
                lst.name,
                "yes" if lst.is_default else "no",
                "public" if lst.is_public else "private",
                str(counts.get(lst.id, 0)),
            )
            for lst in lists
        ]
        c.table(("Slug", "Name", "Default", "Visibility", "Confirmed"), rows)
        return 0


class SendIssueCommand:
    """Queue a draft or scheduled newsletter issue for delivery."""

    name = "newsletter:send-issue"
    description = "Queue a draft or scheduled newsletter issue for delivery."
    params = (click.Argument(["issue_id"], type=int),)

    async def handle(self, c: ConsoleContext) -> int:
        issue_id = int(c.params["issue_id"])
        try:
            count = await dispatch_issue(issue_id)
        except (LookupError, ValueError) as exc:
            raise click.ClickException(str(exc)) from exc
        c.info(f"Queued newsletter issue {issue_id} for {count} subscriber(s).")
        return 0


class ScheduleRunNewsletterCommand:
    """Dispatch all scheduled newsletter issues whose scheduled_at <= now."""

    name = "newsletter:schedule-run"
    description = "Dispatch due scheduled newsletter issues."

    async def handle(self, c: ConsoleContext) -> int:
        report = await run_scheduled_issues()
        c.info(f"Dispatched {report.dispatched} scheduled issue(s).")
        return 0


class ImportSubscribersCommand:
    """Import subscribers from a CSV file."""

    name = "newsletter:import"
    description = "Import newsletter subscribers from a CSV file."
    params = (
        click.Argument(["csv_path"], type=click.Path(exists=True, dir_okay=False, path_type=Path)),
        click.Option(["--list", "list_slugs"], multiple=True, help="List slug(s) to assign."),
        click.Option(
            ["--status"],
            default="confirmed",
            type=click.Choice(["confirmed", "pending"]),
            help="Default subscriber status.",
        ),
    )

    async def handle(self, c: ConsoleContext) -> int:
        csv_path: Path = c.params["csv_path"]
        list_slugs: tuple[str, ...] = tuple(c.params.get("list_slugs") or ())
        status = str(c.params.get("status") or "confirmed")
        list_ids = await resolve_list_ids(list_slugs) if list_slugs else None
        import asyncio

        raw = await asyncio.to_thread(csv_path.read_bytes)
        report = await import_subscribers_csv(raw, default_status=status, list_ids=list_ids)
        c.info(f"Imported: {report.imported}, updated: {report.updated}, skipped: {report.skipped}")
        for err in report.errors:
            c.warning(err)
        return 1 if report.errors and report.imported == 0 and report.updated == 0 else 0


class SyncNewsletterCommand:
    """Sync Markdown ``.md`` files with frontmatter into newsletter issues."""

    name = "newsletter:sync"
    description = "Sync Markdown (.md) files into draft/scheduled newsletter issues."
    params = (
        click.Argument(
            ["path"],
            required=False,
            type=click.Path(exists=True, file_okay=False, path_type=Path),
        ),
        click.Option(
            ["--prune"],
            is_flag=True,
            default=False,
            help="Delete synced draft issues whose .md file was removed.",
        ),
    )

    async def handle(self, c: ConsoleContext) -> int:
        target: Path | None = c.params.get("path") or services_of(Settings).newsletters_dir
        if target is None:
            raise click.ClickException(
                "No directory given and NewsletterPackage(newsletters_dir=...) is not configured."
            )
        prune = bool(c.params.get("prune"))
        report = await sync_markdown_dir(target, prune=prune)
        c.info(
            f"Created: {report.created}, updated: {report.updated}, "
            f"skipped: {report.skipped}, pruned: {report.pruned}"
        )
        for err in report.errors:
            c.warning(err)
        return 1 if report.errors else 0
