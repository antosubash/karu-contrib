"""What an admin should look at now, for the first page of the panel."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial

from karu import App, require_app
from karu.dates import now
from karu.i18n import gettext as _
from karu.i18n import ngettext

from karu_contrib.admin.failed_jobs import newest_failed
from karu_contrib.admin.task_runs import last_runs, late_since, task_id
from karu_contrib.admin.urls import address

__all__ = ["Problem", "find_problems"]

_TIMEOUT = 3.0
_RECENT = timedelta(days=7)
_PATIENCE = timedelta(minutes=5)
_BATCH = 100


@dataclass(frozen=True, slots=True)
class Problem:
    """One line for the admin, and the page that says more."""

    kind: str
    """What is wrong, which stays the same while the text counts more of it."""

    text: str
    url: str = ""
    about: frozenset[str] = frozenset()
    """What it is wrong with, such as the names of queues. Another name makes the problem new."""

    count: int = 0
    """How many failures it is about, where they have no names. More of them make it new."""

    since: datetime | None = None
    """When the problem started (or last failed), when known."""

    @property
    def is_wait(self) -> bool:
        """Return whether something waits or is unknown, and did not fail."""
        return self.kind.endswith((".late", ".no_worker", ".unknown", ".waiting"))


async def find_problems() -> list[Problem]:
    """Ask every part of the app. One that doesn't answer is a problem too, and hides no other."""
    app = require_app("karu_admin")
    checks: list[tuple[str, str, Callable[[App], Awaitable[list[Problem]]]]] = [
        ("migrations", _("the migrations"), _migrations),
        *(
            (f"cache:{name}", _("the cache {name}", name=name), partial(_cache, name))
            for name in app.cache.stores()
        ),
        ("queues", _("the queues"), _queues),
        ("failed_jobs", _("the failed jobs"), _failed_jobs),
        ("schedule", _("the schedule"), _schedule),
        ("workflows", _("the workflows"), _workflows),
    ]
    problems: list[Problem] = []
    for part, name, check in checks:
        try:
            async with asyncio.timeout(_TIMEOUT):
                problems += await check(app)
        except Exception as exc:
            await app.error_reporter.report(exc, phase="admin.overview")
            reason = type(exc).__name__
            text = _(
                "Could not check {name} ({reason}). The log says more.", name=name, reason=reason
            )
            problems.append(Problem(f"{part}.no_answer", text))
    return problems


async def _migrations(app: App) -> list[Problem]:
    waiting = [found for found in await app.migrator().status() if not found.ran]
    if not waiting:
        return []
    text = ngettext(
        "{n} migration has not run. Run the migrate command.",
        "{n} migrations have not run. Run the migrate command.",
        len(waiting),
    )
    return [Problem("migrations.waiting", text, about=frozenset(found.name for found in waiting))]


async def _cache(name: str, app: App) -> list[Problem]:
    await app.cache.use(name).get("karu_admin:overview")
    return []


async def _queues(app: App) -> list[Problem]:
    waiting: set[tuple[str, str]] = set()
    oldest: datetime | None = None
    late = now() - _PATIENCE
    for connection in app.queue.driver_names():
        since = await app.queue.waiting_since(connection=connection)
        for queue, start in since.items():
            if start < late:
                waiting.add((connection, queue))
                if oldest is None or start < oldest:
                    oldest = start
    if not waiting:
        return []
    text = ngettext(
        "Jobs have waited for more than 5 minutes on {n} queue: {names}. Is queue:work running?",
        "Jobs have waited for more than 5 minutes on {n} queues: {names}. Is queue:work running?",
        len(waiting),
        names=", ".join(sorted({queue for _connection, queue in waiting})),
    )
    about = frozenset(f"{connection}:{queue}" for connection, queue in waiting)
    return [Problem("queues.no_worker", text, about=about, since=oldest)]


async def _failed_jobs(_app: App) -> list[Problem]:
    jobs, total = await newest_failed(1)
    if not total:
        return []
    since = jobs[0][1].failed_at if jobs else None
    return [
        Problem(
            "failed_jobs",
            ngettext("{n} failed job", "{n} failed jobs", total),
            address("jobs.index"),
            count=total,
            since=since,
        )
    ]


async def _schedule(app: App) -> list[Problem]:
    page = address("schedule.index")
    runs = await last_runs()
    ran = [(task, run) for task in app.schedule.tasks if (run := runs.get(task_id(task)))]
    late = {task_id(task): due for task, run in ran if (due := late_since(task, run)) is not None}
    failed = [(task_id(task), run.started_at) for task, run in ran if run.status == "failed"]
    unknown = app.schedule.unknown_targets(app)
    problems: list[Problem] = []
    if late:
        text = ngettext(
            "{n} scheduled task is late. Is schedule:work running?",
            "{n} scheduled tasks are late. Is schedule:work running?",
            len(late),
        )
        problems.append(
            Problem("schedule.late", text, page, frozenset(late), since=min(late.values()))
        )
    if failed:
        text = ngettext(
            "The last run of {n} scheduled task failed.",
            "The last runs of {n} scheduled tasks failed.",
            len(failed),
        )
        failed_times = [at for _tid, at in failed if at is not None]
        problems.append(
            Problem(
                "schedule.failed",
                text,
                page,
                frozenset(tid for tid, _at in failed),
                since=min(failed_times) if failed_times else None,
            )
        )
    if unknown:
        text = ngettext(
            "{n} scheduled task names something that the app doesn't have.",
            "{n} scheduled tasks name something that the app doesn't have.",
            len(unknown),
        )
        problems.append(Problem("schedule.unknown", text, page, frozenset(unknown)))
    return problems


async def _workflows(app: App) -> list[Problem]:
    manager = app.workflows
    if not manager.registered_workflows():
        return []
    problems: list[Problem] = []
    if failed := await manager.count_runs(status="failed", updated_since=now() - _RECENT):
        latest = await manager.list_runs(status="failed", limit=1)
        since = latest[0].updated_at if latest else None
        text = ngettext(
            "{n} workflow run failed in the last 7 days.",
            "{n} workflow runs failed in the last 7 days.",
            failed,
        )
        page = address("workflows.index") + "?status=failed"
        problems.append(Problem("workflows.failed", text, page, count=failed, since=since))
    abandoned, abandoned_since = await _abandoned_workflows(app)
    if abandoned:
        text = _("Some workflow runs lost their worker halfway. Is workflow:recover scheduled?")
        page = address("workflows.index") + "?status=running"
        problems.append(
            Problem("workflows.no_worker", text, page, abandoned, since=abandoned_since)
        )
    return problems


async def _abandoned_workflows(app: App) -> tuple[frozenset[str], datetime | None]:
    """Look at every run that is marked as running, which are about as many as there are workers."""
    names: set[str] = set()
    oldest: datetime | None = None
    offset = 0
    current = now()
    while runs := await app.workflows.list_runs(status="running", limit=_BATCH, offset=offset):
        for run in runs:
            if run.is_abandoned(current):
                names.add(run.name)
                if run.updated_at is not None and (oldest is None or run.updated_at < oldest):
                    oldest = run.updated_at
        offset += _BATCH
    return frozenset(names), oldest
