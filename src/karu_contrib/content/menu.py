"""The studio's navigation."""

from __future__ import annotations

from karu import App
from karu.i18n import gettext_noop

from karu_contrib._frame import Link, LinkGroup

__all__ = ["menu_groups", "menu_shortcuts"]


def menu_groups(app: App, *, newsletter: bool, admin_url: str | None) -> list[LinkGroup]:
    """Return the links to the studio's pages, the page builder and the admin panel."""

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
    if newsletter:
        groups.append(
            LinkGroup(
                gettext_noop("Newsletter"),
                [
                    Link("issues", gettext_noop("Issues"), url("content.issues.index"), "mail"),
                    Link(
                        "subscribers",
                        gettext_noop("Subscribers"),
                        url("content.subscribers.index"),
                        "users",
                    ),
                ],
            )
        )
    site = []
    if app.urls.has("pages.index"):
        site.append(Link("pages", gettext_noop("Page Builder"), url("pages.index"), "page"))
    if admin_url:
        site.append(Link("admin", gettext_noop("Admin"), admin_url, "person"))
    return [*groups, LinkGroup(gettext_noop("Site"), site)] if site else groups


def menu_shortcuts(groups: list[LinkGroup]) -> list[Link]:
    """Return the links for the bar of a phone: what is written and, if there is one, its mail."""
    links = {link.key: link for group in groups for link in group.links}
    wanted = ("entries", "issues", "subscribers")
    if "issues" not in links:
        wanted = ("entries", "tags", "snapshots")
    return [links[key] for key in wanted]
