"""Live runtime settings and management handlers for ``/analytics/settings``."""

from __future__ import annotations

from typing import Any

from karu import require_app, services_of
from karu.settings import parse_setting_input
from karu.web import Request, Response, redirect

from karu_contrib.analytics.buffer import AnalyticsBuffer, flush, recording_paused
from karu_contrib.analytics.pages import page, route_url
from karu_contrib.analytics.settings import ANALYTICS_RECORDING, AnalyticsConfig
from karu_contrib.analytics.store import clear_all

__all__ = ["clear_data", "destroy", "index", "toggle_recording", "update"]


async def index(request: Request) -> Response:
    """Render live ``karu.settings`` controls and buffer status."""
    cfg = services_of(AnalyticsConfig)
    buf = services_of(AnalyticsBuffer)
    settings_mgr = require_app("karu_analytics").settings
    definitions = settings_mgr.definitions_snapshot()
    items: list[dict[str, Any]] = []
    with recording_paused():
        overrides = await settings_mgr.overrides()
    for key in cfg.runtime_keys:
        defn = definitions.get(key)
        if defn is None:
            continue
        items.append(
            {
                "key": key,
                "label": defn.label or key,
                "description": defn.description or "",
                "kind": defn.kind,
                "value": overrides.get(key, defn.default),
                "default": defn.default,
                "update_url": route_url("settings.update", key=key),
                "reset_url": route_url("settings.destroy", key=key),
            }
        )
    return await page(
        request,
        "settings",
        {
            "items": items,
            "pending_count": buf.pending_count,
            "dropped_count": buf.dropped,
            "clear_url": route_url("settings.clear"),
        },
        section="settings",
    )


async def toggle_recording(request: Request) -> Response:
    """Toggle ``analytics.recording`` live."""
    settings_mgr = require_app("karu_analytics").settings
    with recording_paused():
        current = bool(await settings_mgr.get(ANALYTICS_RECORDING))
        await settings_mgr.set(ANALYTICS_RECORDING, not current)
        settings_mgr.flush_cache()
    state = "resumed" if not current else "paused"
    request.session.flash("analytics_status", f"Analytics recording {state}.")
    return redirect(route_url("overview"), status=303)


async def update(request: Request) -> Response:
    """Update a single runtime analytics setting."""
    cfg = services_of(AnalyticsConfig)
    key = request.path_params.get("key", "")
    settings_mgr = require_app("karu_analytics").settings
    defn = settings_mgr.definitions_snapshot().get(key)
    if key not in cfg.runtime_keys or defn is None:
        request.session.flash("analytics_problem", f"Unknown analytics setting: {key!r}.")
        return redirect(route_url("settings.index"), status=303)

    form = await request.form()
    raw_item = form.get("value", "false" if defn.kind == "bool" else "")
    raw = raw_item if isinstance(raw_item, str) else ("false" if defn.kind == "bool" else "")

    try:
        parsed = parse_setting_input(defn, raw)
        with recording_paused():
            await settings_mgr.set(key, parsed)
            settings_mgr.flush_cache()
    except ValueError as exc:
        request.session.flash("analytics_problem", str(exc))
    else:
        request.session.flash("analytics_status", f"Updated {defn.label or key}.")
    return redirect(route_url("settings.index"), status=303)


async def destroy(request: Request) -> Response:
    """Reset a runtime analytics setting to its default value."""
    cfg = services_of(AnalyticsConfig)
    key = request.path_params.get("key", "")
    settings_mgr = require_app("karu_analytics").settings
    defn = settings_mgr.definitions_snapshot().get(key)
    if key not in cfg.runtime_keys or defn is None:
        request.session.flash("analytics_problem", f"Unknown analytics setting: {key!r}.")
        return redirect(route_url("settings.index"), status=303)

    with recording_paused():
        await settings_mgr.reset(key)
        settings_mgr.flush_cache()
    request.session.flash("analytics_status", f"Reset {defn.label or key} to default.")
    return redirect(route_url("settings.index"), status=303)


async def clear_data(request: Request) -> Response:
    """Clear all stored analytics rollups and daily uniques."""
    await flush()
    removed = await clear_all()
    request.session.flash("analytics_status", f"Cleared {removed} analytics row(s).")
    return redirect(route_url("settings.index"), status=303)
