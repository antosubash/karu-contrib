"""The studio's navigation."""

from __future__ import annotations

from karu import App
from karu.i18n import gettext_noop

from karu_contrib._frame import Link, LinkGroup

__all__ = ["menu_groups", "menu_shortcuts"]


def menu_groups(app: App, *, newsletter: bool, admin_url: str | None) -> list[LinkGroup]:
    """Return the links to the studio's pages, the page builder, newsletter and admin panel."""

    def url(name: str) -> str:
        return app.urls.route_path(name)

    groups = [
        LinkGroup(
            gettext_noop("Write"),
            [
                Link("entries", gettext_noop("Entries"), url("content.index"), "pen"),
                Link("tags", gettext_noop("Tags"), url("content.tags.index"), "tag"),
                Link(
                    "snapshots",
                    gettext_noop("Snapshots"),
                    url("content.snapshots.index"),
                    "history",
                ),
            ],
        )
    ]
    site = []
    if newsletter and app.urls.has("newsletter.index"):
        site.append(Link("newsletter", gettext_noop("Newsletter"), url("newsletter.index"), "mail"))
    if app.urls.has("pages.index"):
        site.append(Link("pages", gettext_noop("Page Builder"), url("pages.index"), "page"))
    if admin_url:
        site.append(Link("admin", gettext_noop("Admin"), admin_url, "person"))
    return [*groups, LinkGroup(gettext_noop("Site"), site)] if site else groups


def menu_shortcuts(groups: list[LinkGroup]) -> list[Link]:
    """Return the links for the bar of a phone."""
    links = {link.key: link for group in groups for link in group.links}
    wanted = ("entries", "tags", "snapshots")
    return [links[key] for key in wanted if key in links]
