"""The menu of the pages: the app's own links, and the list of teams."""

from __future__ import annotations

from collections.abc import Iterable

from karu import require_app
from karu.i18n import gettext_noop

from karu_contrib._frame import Link

__all__ = ["SHORTCUTS", "app_menu", "menu_links", "path_of"]

SHORTCUTS = 3  # in the bar of a phone, where "More" is the fourth


def menu_links(menu: dict[str, str], links: Iterable[tuple[str, str]]) -> list[Link]:
    """Return the links of the menu. The teams are always among the shortcuts of a phone."""
    found = [Link(f"app:{path}", label, path, "link") for label, path in links]
    if "dashboard" in menu:
        home = Link("app:dashboard", gettext_noop("Dashboard"), menu["dashboard"], "home")
        found.insert(0, home)
    address = require_app("karu_teams").urls.route_path("teams.index")
    found.insert(
        min(len(found), SHORTCUTS - 1), Link("teams", gettext_noop("Teams"), address, "users")
    )
    return found


def app_menu() -> dict[str, str]:
    """Return what the menu links to in the app: its ``dashboard`` and its ``logout`` route.

    Logging out changes something, so it needs a form: ``logout_method`` is what that form sends.
    An app whose ``logout`` route takes only GET, or has neither route, gets no button.
    """
    app = require_app("karu_teams")
    menu = {}
    if dashboard := path_of("dashboard"):
        menu["dashboard"] = dashboard
    if logout := path_of("logout"):
        methods = next(row.methods for row in app.route_entries() if row.name == "logout")
        method = next((one for one in ("DELETE", "POST") if one in methods), None)
        if method is not None:
            menu["logout"] = logout
            menu["logout_method"] = method
    return menu


def path_of(name: str) -> str | None:
    """Return the address of a route of the app, or None if there is none that needs no values."""
    urls = require_app("karu_teams").urls
    if not urls.has(name):
        return None
    try:
        return urls.route_path(name)
    except (KeyError, ValueError):  # such as "/{locale}/logout"
        return None
