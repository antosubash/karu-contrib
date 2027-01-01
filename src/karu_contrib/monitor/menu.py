"""The monitor's navigation."""

from __future__ import annotations

from collections.abc import Callable

from karu import App
from karu.i18n import gettext_noop

from karu_contrib._frame import Link, LinkGroup

__all__ = ["menu_groups", "menu_shortcuts"]

_SHORTCUTS = ("overview", "requests", "exceptions")  # and "More" is the fourth on a phone


def menu_groups(app: App, route_url: Callable[[str], str]) -> list[LinkGroup]:
    """Return the links to the monitor's pages, and one to the admin panel if the app has it."""
    recorded = [
        Link("overview", gettext_noop("Overview"), route_url("overview"), "grid"),
        Link("requests", gettext_noop("Requests"), route_url("requests.index"), "swap"),
        Link("queries", gettext_noop("Queries"), route_url("queries.index"), "data"),
        Link("exceptions", gettext_noop("Exceptions"), route_url("exceptions.index"), "bug"),
        Link("activity", gettext_noop("Activity"), route_url("activity.index"), "history"),
    ]
    more = [Link("settings", gettext_noop("Settings"), route_url("settings.index"), "cog")]
    if app.urls.has("admin.dashboard"):
        address = app.urls.route_path("admin.dashboard")
        more.append(Link("admin", gettext_noop("Admin"), address, "person"))
    return [LinkGroup("", recorded), LinkGroup(gettext_noop("Control"), more)]


def menu_shortcuts(groups: list[LinkGroup]) -> list[Link]:
    """Return the links for the bar of a phone."""
    links = {link.key: link for group in groups for link in group.links}
    return [links[key] for key in _SHORTCUTS]
