"""Package registration for ``karu_contrib.analytics``."""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from karu import Registrar
from karu.brand import Brand, ThemeStylesheet
from karu.middleware import MiddlewareStacks
from karu.queue import JobFailed, JobProcessed
from karu.schedule import ScheduledTaskFailed, ScheduledTaskFinished, ScheduledTaskSkipped
from karu.session import StartSession
from karu.task import Tick
from karu.workflow import RunCancelled, RunCompleted, RunFailed

from karu_contrib._frame import add_frame
from karu_contrib.analytics.buffer import AnalyticsBuffer, flush
from karu_contrib.analytics.collectors import (
    AUTH_EVENTS,
    AnalyticsMiddleware,
    on_ai_usage,
    on_auth_event,
    on_job_failed,
    on_job_processed,
    on_run_cancelled,
    on_run_completed,
    on_run_failed,
    on_task_failed,
    on_task_finished,
    on_task_skipped,
)
from karu_contrib.analytics.commands import ClearCommand, PruneCommand, SummaryCommand
from karu_contrib.analytics.migrations import MIGRATIONS
from karu_contrib.analytics.routes import routes_at
from karu_contrib.analytics.rules import Rule, ability
from karu_contrib.analytics.settings import AnalyticsConfig, build_runtime_settings

__all__ = ["AnalyticsPackage"]

_HERE = Path(__file__).parent


@dataclass(frozen=True, slots=True)
class AnalyticsPackage:
    """Self-hosted, privacy-first page-visit and operational analytics for Karu.

    Add with ``Options(packages=(AnalyticsPackage(),))``.

    Only boot-time options live here and in ``ANALYTICS_ENABLED``. Live settings (recording,
    bot filtering, ignored paths, retention days, per-collector toggles) live on ``karu.settings``
    and can be edited at ``/analytics/settings``.
    """

    path: str = "/analytics"
    """Mount path for the analytics dashboard UI."""

    can_view: Rule | None = None
    """Who may view ``/analytics``. ``None`` allows local dev only and denies other envs."""

    can_manage: Rule | None = None
    """Who may change analytics settings or clear data. Defaults to ``can_view``."""

    session: StartSession = field(default_factory=StartSession)
    """Session middleware matching the app's session store."""

    brand: Brand | None = None
    """Optional brand override for ``/analytics`` pages."""

    flush_interval: float = 5.0
    """How often (in seconds) the background tick flushes buffered events to the database."""

    max_buffer: int = 2000
    """Maximum buffered page or operation events per process before dropping gracefully."""

    def register(self, r: Registrar) -> None:
        if self.flush_interval <= 0:
            r.problems.append(ValueError("AnalyticsPackage.flush_interval must be > 0."))
            return
        if self.max_buffer < 100:
            r.problems.append(ValueError("AnalyticsPackage.max_buffer must be >= 100."))
            return

        enabled = r.env.bool_("ANALYTICS_ENABLED", True)
        base = "/" + self.path.strip("/") if self.path.strip("/") else ""
        is_local = r.config.app.env == "local"

        runtime_defs = build_runtime_settings()
        for defn in runtime_defs:
            r.setting(defn)

        stylesheet = (
            ThemeStylesheet.from_tokens(self.brand.tokens, path=f"{base}/_theme.css")
            if self.brand is not None
            else None
        )
        view_ability = ability(self.can_view) if self.can_view is not None else None
        manage_rule = self.can_manage if self.can_manage is not None else self.can_view
        manage_ability = ability(manage_rule) if manage_rule is not None else None

        cfg = AnalyticsConfig(
            enabled=enabled,
            path=base,
            can_view=view_ability,
            can_manage=manage_ability,
            brand=self.brand,
            stylesheet=stylesheet,
            is_local=is_local,
            flush_interval=self.flush_interval,
            max_buffer=self.max_buffer,
            runtime_keys=tuple(d.key for d in runtime_defs),
        )
        buf = AnalyticsBuffer(max_size=self.max_buffer)
        r.services(cfg, buf)
        r.migrations(*MIGRATIONS)
        r.commands(PruneCommand(), ClearCommand(), SummaryCommand())
        r.views("analytics", _HERE / "views")
        r.translations(_HERE / "locales")
        if not enabled:
            return

        add_frame(r, "analytics")
        r.middleware(_add_analytics_middleware)
        r.ticks(Tick("analytics:flush", interval=self.flush_interval, fn=flush))
        r.on_shutdown(flush)
        r.listen(JobProcessed, on_job_processed)
        r.listen(JobFailed, on_job_failed)
        r.listen(ScheduledTaskFinished, on_task_finished)
        r.listen(ScheduledTaskFailed, on_task_failed)
        r.listen(ScheduledTaskSkipped, on_task_skipped)
        r.listen(RunCompleted, on_run_completed)
        r.listen(RunFailed, on_run_failed)
        r.listen(RunCancelled, on_run_cancelled)
        for auth_evt in AUTH_EVENTS:
            r.listen(auth_evt, on_auth_event)
        try:
            from karu.ai import AIUsageRecorded
        except ImportError:
            AIUsageRecorded = None  # noqa: N806
        if AIUsageRecorded is not None:
            r.listen(AIUsageRecorded, on_ai_usage)

        r.bare(routes_at(self.path, self.session, stylesheet=stylesheet))
        if importlib.util.find_spec("croniter") is not None:
            r.schedule(_schedule_prune)


def _add_analytics_middleware(stacks: MiddlewareStacks) -> None:
    stacks.global_.prepend(AnalyticsMiddleware())


def _schedule_prune(schedule: Any) -> None:
    schedule.command("analytics:prune").daily().without_overlapping().on_one_server()
