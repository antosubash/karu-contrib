"""Navigation menu for the Newsletter Studio using ``karu_contrib._frame``."""

from __future__ import annotations

from karu import App, services_of
from karu.i18n import gettext_noop
from karu.web import Request

from karu_contrib._frame import Link, LinkGroup
from karu_contrib.newsletter.settings import Settings
from karu_contrib.newsletter.urls import address

__all__ = ["menu_groups", "menu_shortcuts", "studio_nav"]

_SHORTCUTS = ("overview", "issues", "subscribers")


def menu_groups(app: App) -> list[LinkGroup]:
    """Return navigation groups for the Newsletter Studio."""
    primary = [
        Link("overview", gettext_noop("Overview"), address("index"), "grid"),
        Link("issues", gettext_noop("Issues"), address("issues.index"), "mail"),
        Link("subscribers", gettext_noop("Subscribers"), address("subscribers.index"), "users"),
        Link("lists", gettext_noop("Lists"), address("lists.index"), "list"),
    ]
    links: list[Link] = []
    settings = services_of(Settings)
    if settings.enable_archive:
        links.append(
            Link("archive", gettext_noop("Public archive"), address("public.archive.index"), "page")
        )
    if app.urls.has("content.index"):
        links.append(
            Link("content", gettext_noop("Content"), app.urls.route_path("content.index"), "file")
        )
    if app.urls.has("admin.dashboard"):
        links.append(
            Link("admin", gettext_noop("Admin"), app.urls.route_path("admin.dashboard"), "person")
        )
    groups = [LinkGroup("", primary)]
    if links:
        groups.append(LinkGroup(gettext_noop("Links"), links))
    return groups


def menu_shortcuts(groups: list[LinkGroup]) -> list[Link]:
    """Return the phone bottom-bar shortcuts."""
    by_key = {link.key: link for group in groups for link in group.links}
    return [by_key[key] for key in _SHORTCUTS if key in by_key]


def studio_nav(request: Request, active: str) -> dict[str, object]:
    """Return shared template context for every Newsletter Studio page."""
    settings = services_of(Settings)
    groups = menu_groups(request.app)
    return {
        "brand": settings.brand_of(request.app),
        "active_nav": active,
        "menu_groups": groups,
        "menu_shortcuts": menu_shortcuts(groups),
        "archive_enabled": settings.enable_archive,
    }
