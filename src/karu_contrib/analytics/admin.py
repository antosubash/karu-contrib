"""Optional ``karu_contrib.admin`` integration: ``AdminPackage(pages=analytics_admin_pages())``.

This is the only module in ``karu_contrib.analytics`` that imports ``karu_contrib.admin``.
"""

from __future__ import annotations

from typing import Any

import karu
from karu import settings as karu_settings
from karu.auth import Ability
from karu.i18n import gettext_noop
from karu.routing import Router
from karu.web import Request, Response, html

try:
    from karu_contrib.admin import AdminPages, page
except ModuleNotFoundError as exc:
    if exc.name != "karu_contrib.admin":
        raise
    raise ImportError(
        "karu_contrib.analytics.admin adds pages to the admin panel, which isn't installed: "
        'uv add "karu-contrib[admin]"'
    ) from exc

from karu_contrib.analytics.buffer import flush, recording_paused
from karu_contrib.analytics.formats import number_formats
from karu_contrib.analytics.rules import Rule
from karu_contrib.analytics.settings import ANALYTICS_RECORDING, AnalyticsConfig
from karu_contrib.analytics.store import overview_summary

__all__ = ["analytics_admin_pages"]


async def _admin_analytics_index(request: Request) -> Response:
    del request
    try:
        cfg = karu.services_of(AnalyticsConfig)
    except LookupError:
        return html(
            "<p>AnalyticsPackage is not registered in Options(packages=...).</p>",
            status=200,
        )

    if not cfg.enabled:
        return await page(
            "analytics::admin_summary",
            {
                "enabled": False,
                "analytics_path": cfg.path,
                "recording": False,
                "summary": None,
            },
        )

    await flush()
    with recording_paused():
        recording = bool(await karu_settings.get(ANALYTICS_RECORDING))
    summary = await overview_summary("7d")
    return await page(
        "analytics::admin_summary",
        {
            "enabled": True,
            "analytics_path": cfg.path,
            "recording": recording,
            "summary": summary,
            **number_formats(),
        },
    )


def _analytics_admin_routes(router: Router) -> None:
    router.get("/", _admin_analytics_index).name("index")


def analytics_admin_pages(
    *,
    name: str = "analytics",
    label: str = gettext_noop("Analytics"),
    can_view: Rule | Ability[Any] | None = None,
) -> tuple[AdminPages, ...]:
    """Return an ``AdminPages`` tuple linking the admin panel to ``karu_contrib.analytics``."""
    return (
        AdminPages(
            name=name,
            label=label,
            routes=_analytics_admin_routes,
            can_view=can_view,
            icon="pulse",
        ),
    )
