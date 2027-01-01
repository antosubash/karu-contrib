"""Shared template rendering helper for ``karu-monitor`` pages."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

from karu import require_app
from karu.view import view
from karu.web import Request, Response

from karu_contrib.monitor.formats import number_formats
from karu_contrib.monitor.menu import menu_groups, menu_shortcuts
from karu_contrib.monitor.middleware import can_manage_now
from karu_contrib.monitor.recorder import recording_paused
from karu_contrib.monitor.settings import MONITOR_RECORDING

__all__ = ["format_json", "kind_urls", "page", "route_url"]


def route_url(name: str, *args: Any, **kwargs: Any) -> str:
    """Build a relative URL for a named ``monitor.*`` route."""
    return require_app("karu_monitor").urls.route_path(f"monitor.{name}", *args, **kwargs)


def kind_urls(route: str, name: str, **kept: str | None) -> Callable[[str], str]:
    """Return what gives the address of a list with another kind, and the same search."""
    others = {key: value for key, value in kept.items() if value}

    def address(kind: str) -> str:
        return route_url(route, **others, **({name: kind} if kind else {}))

    return address


def format_json(value: Any) -> str:
    """Pretty-print JSON data for safe display in ``<pre>`` blocks."""
    return json.dumps(value, indent=2, ensure_ascii=False, default=str)


async def page(
    request: Request,
    template: str,
    data: Mapping[str, Any],
    *,
    section: str,
    status: int = 200,
) -> Response:
    """Render ``monitor::<template>`` with shared navigation, status, and flash state."""
    with recording_paused():
        recording = bool(await require_app("karu_monitor").settings.get(MONITOR_RECORDING))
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
            "requests": route_url("requests.index"),
            "queries": route_url("queries.index"),
            "exceptions": route_url("exceptions.index"),
            "activity": route_url("activity.index"),
            "settings": route_url("settings.index"),
            "toggle_recording": route_url("settings.toggle_recording"),
        },
        "route_url": route_url,
        "format_json": format_json,
    }
    return view(f"monitor::{template}", context, status=status)
