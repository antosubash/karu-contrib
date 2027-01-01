"""The first page of the panel."""

from __future__ import annotations

import platform

import karu
from karu import require_app, services_of
from karu.auth import allows
from karu.config.env import is_production_env
from karu.dates import now
from karu.web import Request, Response

from karu_contrib.admin.attention import Problem, find_problems
from karu_contrib.admin.display import since_text, text_of
from karu_contrib.admin.pages import page
from karu_contrib.admin.privacy import without_secrets
from karu_contrib.admin.settings import Settings

_NEXT_TASKS = 3


async def index(request: Request) -> Response:
    """Show what is running, and to operators what needs them."""
    app = request.app.config.app
    can_operate = await allows(services_of(Settings).can_operate)
    problems = [_problem_row(p) for p in await find_problems()] if can_operate else []
    return await page(
        "dashboard",
        {
            "problems": problems,
            "next_tasks": _next_tasks() if can_operate else [],
            "app_name": app.name,
            "environment": app.env,
            "debug_in_production": app.debug and is_production_env(app.env),
            "karu_version": karu.__version__,
            "python_version": platform.python_version(),
        },
    )


def _problem_row(problem: Problem) -> dict[str, object]:
    return {
        "text": problem.text,
        "url": problem.url,
        "is_wait": problem.is_wait,
        "since_text": since_text(problem.since),
    }


def _next_tasks() -> list[dict[str, str]]:
    """Return the scheduled tasks that run soonest."""
    tasks = [(task.next_due(now()), task) for task in require_app("karu_admin").schedule.tasks]
    due = sorted(((when, task) for when, task in tasks if when), key=lambda one: one[0])
    return [
        {
            "name": str(without_secrets(task.display_name())),
            "about": ", ".join((task.description_text or task.expr, *task.filter_labels)),
            "when": text_of(when),
        }
        for when, task in due[:_NEXT_TASKS]
    ]
