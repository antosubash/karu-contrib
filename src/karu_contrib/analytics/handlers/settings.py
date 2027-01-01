"""Live runtime settings and management handlers for ``/analytics/settings``."""

from __future__ import annotations

from karu import require_app, services_of
from karu.i18n import gettext as _
from karu.i18n import ngettext
from karu.settings import MemorySettingsStore, parse_setting_input
from karu.web import Request, Response, redirect

from karu_contrib._frame.settings import setting_rows
from karu_contrib.analytics.buffer import AnalyticsBuffer, flush, recording_paused
from karu_contrib.analytics.pages import page, route_url
from karu_contrib.analytics.settings import ANALYTICS_RECORDING, AnalyticsConfig
from karu_contrib.analytics.store import clear_all

__all__ = ["clear_data", "destroy", "index", "toggle_recording", "update"]


async def index(request: Request) -> Response:
    """Render live ``karu.settings`` controls and buffer status."""
    cfg = services_of(AnalyticsConfig)
    buf = services_of(AnalyticsBuffer)
    manager = require_app("karu_analytics").settings
    with recording_paused():
        rows = await setting_rows(manager, cfg.runtime_keys, route_url)
    return await page(
        request,
        "settings",
        {
            "rows": rows,
            "in_memory": isinstance(manager.store, MemorySettingsStore),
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
    message = _("Recording is paused.") if current else _("Recording goes on.")
    request.session.flash("analytics_status", message)
    return redirect(route_url("overview"), status=303)


async def update(request: Request) -> Response:
    """Update a single runtime analytics setting."""
    cfg = services_of(AnalyticsConfig)
    key = request.path_params.get("key", "")
    settings_mgr = require_app("karu_analytics").settings
    defn = settings_mgr.definitions_snapshot().get(key)
    if key not in cfg.runtime_keys or defn is None:
        request.session.flash(
            "analytics_problem", _("There is no setting called {name}.", name=key)
        )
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
        request.session.flash("analytics_status", _("{name} was saved.", name=_(defn.label or key)))
    return redirect(route_url("settings.index"), status=303)


async def destroy(request: Request) -> Response:
    """Reset a runtime analytics setting to its default value."""
    cfg = services_of(AnalyticsConfig)
    key = request.path_params.get("key", "")
    settings_mgr = require_app("karu_analytics").settings
    defn = settings_mgr.definitions_snapshot().get(key)
    if key not in cfg.runtime_keys or defn is None:
        request.session.flash(
            "analytics_problem", _("There is no setting called {name}.", name=key)
        )
        return redirect(route_url("settings.index"), status=303)

    with recording_paused():
        await settings_mgr.reset(key)
        settings_mgr.flush_cache()
    request.session.flash(
        "analytics_status", _("{name} has its default again.", name=_(defn.label or key))
    )
    return redirect(route_url("settings.index"), status=303)


async def clear_data(request: Request) -> Response:
    """Clear all stored analytics rollups and daily uniques."""
    await flush()
    removed = await clear_all()
    request.session.flash(
        "analytics_status", ngettext("{n} row was deleted.", "{n} rows were deleted.", removed)
    )
    return redirect(route_url("settings.index"), status=303)
