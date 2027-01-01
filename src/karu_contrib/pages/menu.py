"""The page builder's navigation."""

from __future__ import annotations

from karu import App
from karu.i18n import gettext_noop

from karu_contrib._frame import Icon, Link, LinkGroup

__all__ = ["menu_groups", "menu_shortcuts"]


def menu_groups(app: App, *, studio_url: str, admin_url: str) -> list[LinkGroup]:
    """Return the links to the builder's pages and to the other panels that the app has."""

    def link(key: str, label: str, route: str, icon: Icon) -> Link:
        return Link(key, label, app.urls.route_path(f"pages.{route}"), icon)

    groups = [
        LinkGroup(
            gettext_noop("Build"),
            [
                link("pages", gettext_noop("Pages"), "index", "page"),
                link("media", gettext_noop("Media"), "media.index", "image"),
                link(
                    "synced_blocks",
                    gettext_noop("Synced sections"),
                    "synced_blocks.index",
                    "swap",
                ),
            ],
        ),
        LinkGroup(
            gettext_noop("Navigation"),
            [
                link("menus", gettext_noop("Menus"), "menus.index", "list"),
                link("chrome", gettext_noop("Headers & Footers"), "chrome.index", "grid"),
                link("redirects", gettext_noop("Redirects"), "redirects.index", "flow"),
            ],
        ),
        LinkGroup(
            gettext_noop("Records"),
            [
                link(
                    "form_submissions",
                    gettext_noop("Submissions"),
                    "form_submissions.index",
                    "mail",
                ),
                link("snapshots", gettext_noop("Snapshots"), "snapshots.index", "history"),
                link("imports", gettext_noop("Import & export"), "imports.create", "box"),
            ],
        ),
    ]
    site = []
    if studio_url:
        site.append(Link("studio", gettext_noop("Content studio"), studio_url, "pen"))
    if admin_url:
        site.append(Link("admin", gettext_noop("Admin"), admin_url, "person"))
    return [*groups, LinkGroup(gettext_noop("Site"), site)] if site else groups


def menu_shortcuts(groups: list[LinkGroup]) -> list[Link]:
    """Return the links for the bar of a phone."""
    links = {link.key: link for group in groups for link in group.links}
    return [links[key] for key in ("pages", "media", "form_submissions")]
