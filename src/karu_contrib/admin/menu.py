"""The panel's navigation: what it links to, in which groups and with which icons."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, get_args

from karu import App
from karu.auth import ModelUsers
from karu.i18n import gettext_noop

from karu_contrib.admin.urls import address

if TYPE_CHECKING:
    from karu_contrib.admin.resources import Section
    from karu_contrib.admin.settings import AddedPages

__all__ = ["GROUPS", "ICONS", "Group", "Icon", "Link", "LinkGroup", "groups_of", "shortcuts"]

type Group = Literal["records", "site", "running", "control"]
"""Where the menu lists a page."""

type Icon = Literal[
    "alert",
    "box",
    "clock",
    "cog",
    "file",
    "flag",
    "flow",
    "grid",
    "history",
    "jobs",
    "log",
    "page",
    "pen",
    "person",
    "pulse",
    "users",
]
"""The icons of ``views/_icons.html``."""

GROUPS: tuple[str, ...] = get_args(Group.__value__)
ICONS: tuple[str, ...] = get_args(Icon.__value__)

_TITLES: Mapping[Group, str] = {
    "records": gettext_noop("Records"),
    "site": gettext_noop("Site"),
    "running": gettext_noop("Running"),
    "control": gettext_noop("Control"),
}
_SHORTCUTS = 3  # and "More" is the fourth on a phone


@dataclass(frozen=True, slots=True)
class Link:
    """One line of the menu."""

    key: str
    """Which pages it stands for, as ``layout.html`` names the open one: ``data:users``."""

    label: str
    url: str
    icon: Icon


@dataclass(frozen=True, slots=True)
class LinkGroup:
    """Links under a title, which is empty for the first page."""

    label: str
    links: Sequence[Link]


def groups_of(
    app: App, sections: Sequence[Section], added: Mapping[str, AddedPages], *, can_operate: bool
) -> list[LinkGroup]:
    """Return the menu of someone who may see these, without the groups that are empty."""
    links: dict[Group, list[Link]] = {
        "records": _records(app, sections),
        "site": _site(app),
        "running": _running(app) if can_operate else [],
        "control": _control(app) if can_operate else [],
    }
    for name, one in added.items():
        link = Link(f"page:{name}", one.label, added_address(name), one.icon)
        links[one.group].append(link)
    overview = Link("overview", gettext_noop("Overview"), address("dashboard"), "grid")
    named = [LinkGroup(_TITLES[group], found) for group, found in links.items() if found]
    return [LinkGroup("", [overview]), *named]


def added_address(name: str) -> str:
    """Return the address of the first of the added pages with this name."""
    return f"{address('dashboard').rstrip('/')}/{name}"


def shortcuts(groups: Sequence[LinkGroup]) -> list[Link]:
    """Return the links for the bar of a phone: the first page, the first records and the jobs.

    Where there are no jobs or no records, the next links of the menu take their place.
    """
    links = [link for group in groups for link in group.links]
    first = links[:2]
    jobs = [link for link in links[2:] if link.key == "tool:jobs"]
    others = [link for link in links[2:] if link.key != "tool:jobs"]
    return [*first, *jobs, *others][:_SHORTCUTS]


def _records(app: App, sections: Sequence[Section]) -> list[Link]:
    users = app.users.model if isinstance(app.users, ModelUsers) else None
    return [
        Link(
            f"data:{section.name}",
            section.label,
            address("records.index", section.name),
            "users" if section.model is users else "file",
        )
        for section in sections
    ]


def _site(app: App) -> list[Link]:
    found: list[Link] = []
    if path := _package_path(app, "pages.index", "pages.synced_blocks.index"):
        found.append(Link("builder", gettext_noop("Page builder"), path, "page"))
    if path := _package_path(app, "content.index", "content.session.show"):
        found.append(Link("studio", gettext_noop("Content studio"), path, "pen"))
    return found


def _running(app: App) -> list[Link]:
    tools: list[tuple[Any, str, str, Icon]] = [
        (True, "jobs", gettext_noop("Jobs"), "jobs"),
        (True, "schedule", gettext_noop("Schedule"), "clock"),
        (app.workflows.registered_workflows(), "workflows", gettext_noop("Workflows"), "flow"),
        (True, "caches", gettext_noop("Cache"), "box"),
    ]
    return _tools(tools)


def _control(app: App) -> list[Link]:
    tools: list[tuple[Any, str, str, Icon]] = [
        (app.features.defined_names(), "features", gettext_noop("Feature flags"), "flag"),
        (app.settings.defined_keys(), "settings", gettext_noop("Settings"), "cog"),
        (app.audit.is_enabled(), "audit", gettext_noop("Audit log"), "log"),
        (True, "history", gettext_noop("History"), "history"),
    ]
    return _tools(tools)


def _tools(tools: Sequence[tuple[Any, str, str, Icon]]) -> list[Link]:
    return [
        Link(f"tool:{name}", label, address(f"{name}.index"), icon)
        for wanted, name, label, icon in tools
        if wanted
    ]


def _package_path(app: App, start: str, proof: str) -> str:
    """Return the address of another package's first page, or nothing if the app lacks it.

    Only its routes tell. An app can have a route named ``start`` of its own, but hardly the
    package's ``proof`` route too.
    """
    try:
        app.urls.route_path(proof)
        return app.urls.route_path(start)
    except KeyError:  # no such route, or one that needs parameters we don't have
        return ""
