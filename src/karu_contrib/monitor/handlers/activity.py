"""Unified activity feed handler for jobs, schedules, workflows, auth, logs, and models."""

from __future__ import annotations

from karu.errors import NotFoundError
from karu.i18n import gettext as _
from karu.i18n import gettext_noop
from karu.web import Request, Response

from karu_contrib.monitor.pages import kind_urls, page
from karu_contrib.monitor.store import (
    entries_in_batch,
    get_entry,
    list_activity,
    tags_for_entries,
)

ACTIVITY_TYPES: tuple[tuple[str, str], ...] = (
    ("job", gettext_noop("Jobs")),
    ("schedule", gettext_noop("Schedule")),
    ("workflow", gettext_noop("Workflows")),
    ("auth", gettext_noop("Logins")),
    ("log", gettext_noop("Logs")),
    ("model", gettext_noop("Models")),
    ("http_client", gettext_noop("HTTP calls")),
    ("mail", gettext_noop("Mail")),
    ("cache", gettext_noop("Cache")),
    ("command", gettext_noop("Commands")),
    ("broadcast", gettext_noop("Broadcasts")),
)
_ALL_TYPE_KEYS = tuple(k for k, _ in ACTIVITY_TYPES)


def _labels() -> dict[str, str]:
    """Return what people read for each type."""
    return {key: _(label) for key, label in ACTIVITY_TYPES}


async def index(request: Request) -> Response:
    """List recorded subsystem activity with optional type and search filters."""
    selected_type = request.query_params.get("type", "").strip().lower()
    active_type = selected_type if selected_type in _ALL_TYPE_KEYS else ""
    search = request.query_params.get("q", "").strip() or None
    types = (active_type,) if active_type else _ALL_TYPE_KEYS
    entries = await list_activity(types, search=search)
    return await page(
        request,
        "activity/index",
        {
            "entries": entries,
            "kinds": [("", _("All")), *_labels().items()],
            "active_kind": active_type,
            "kind_name": "type",
            "kind_url": kind_urls("activity.index", "type", q=search),
            "is_filtered": bool(active_type or search),
            "type_labels": _labels(),
            "search": search or "",
        },
        section="activity",
    )


async def show(request: Request) -> Response:
    """Show one subsystem activity entry and link to its parent request batch if present."""
    entry_id = request.path_value("id")
    entry = await get_entry(entry_id)
    if entry is None or entry.type not in _ALL_TYPE_KEYS:
        raise NotFoundError("Recorded activity entry not found.")
    batch_entries = await entries_in_batch(entry.batch_id)
    tags = await tags_for_entries([entry.id])
    parent_request = next((e for e in batch_entries if e.type == "request"), None)
    return await page(
        request,
        "activity/show",
        {
            "entry": entry,
            "entry_tags": tags.get(entry.id, []),
            "parent_request": parent_request,
            "type_labels": _labels(),
        },
        section="activity",
    )
