"""Shared template rendering helper for ``karu_contrib.analytics`` pages."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from karu import require_app
from karu.view import view
from karu.web import Request, Response

from karu_contrib.analytics.buffer import recording_paused
from karu_contrib.analytics.formats import number_formats
from karu_contrib.analytics.menu import menu_groups, menu_shortcuts
from karu_contrib.analytics.middleware import can_manage_now
from karu_contrib.analytics.settings import ANALYTICS_RECORDING

__all__ = ["page", "route_url"]


def route_url(name: str, *args: Any, **kwargs: Any) -> str:
    """Build a relative URL for a named ``analytics.*`` route."""
    return require_app("karu_analytics").urls.route_path(f"analytics.{name}", *args, **kwargs)


async def page(
    request: Request,
    template: str,
    data: Mapping[str, Any],
    *,
    section: str,
    status: int = 200,
) -> Response:
    """Render ``analytics::<template>`` with the menu and the state of the recording."""
    with recording_paused():
        recording = bool(await require_app("karu_analytics").settings.get(ANALYTICS_RECORDING))
    can_manage = await can_manage_now()
    groups = menu_groups(request.app, route_url)
    context = {
        **data,
        "section": section,
        "recording": recording,
        "can_manage": can_manage,
        "menu_groups": groups,
        "menu_shortcuts": menu_shortcuts(groups),
        **number_formats(),
        "nav": {
            "overview": route_url("overview"),
            "pages": route_url("pages.index"),
            "operations": route_url("operations.index"),
            "settings": route_url("settings.index"),
            "toggle_recording": route_url("settings.toggle_recording"),
        },
    }
    return view(f"analytics::{template}", context, status=status)
