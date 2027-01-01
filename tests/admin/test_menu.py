"""The menu of the panel: its groups, and the links that a phone shows first."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

import pytest
from admin_app import User, app_options, signed_in
from karu.routing import Router
from karu.web import Request, Response, html
from panel_menu import menu_links

from karu_contrib.admin import AdminPackage, AdminPages, Resource, anyone
from karu_contrib.admin.menu import Link, LinkGroup, shortcuts
from karu_contrib.admin.rules import no_one


async def _nothing(_request: Request) -> Response:
    return html("")


def _routes(router: Router) -> None:
    router.get("/", _nothing).name("index")


TEAMS = AdminPages("teams", "Teams", _routes, can_view=anyone, group="records", icon="person")


def _panel(can_operate: Any) -> AdminPackage:
    return AdminPackage(
        (Resource(User),), can_enter=anyone, can_operate=can_operate, pages=(TEAMS,)
    )


def _titles(text: str) -> list[str]:
    return re.findall(r'<h2 id="menu-\d+">(.*?)</h2>', text)


async def test_the_menu_has_groups_and_the_name_of_the_account() -> None:
    async with signed_in(app_options(_panel(anyone))) as client:
        page = (await client.get("/admin")).assert_ok()
    assert _titles(page.text) == ["Records", "Running", "Control"]
    assert list(menu_links(page.text)) == [
        *("Overview", "Users", "Teams"),
        *("Jobs", "Schedule", "Cache", "Settings", "History"),
    ]
    page.assert_see('<p class="menu-account">Ada</p>')


async def test_a_group_without_links_has_no_title() -> None:
    async with signed_in(app_options(_panel(no_one))) as client:
        page = (await client.get("/admin")).assert_ok()
    assert _titles(page.text) == ["Records"]


@pytest.mark.parametrize(
    ("keys", "first"),
    [
        (("overview",), ("overview",)),
        (("overview", "data:a", "data:b", "data:c"), ("overview", "data:a", "data:b")),
        (("overview", "data:a", "data:b", "tool:jobs"), ("overview", "data:a", "tool:jobs")),
        (("overview", "tool:jobs", "tool:schedule"), ("overview", "tool:jobs", "tool:schedule")),
    ],
)
def test_a_phone_shows_the_first_records_and_the_jobs(
    keys: tuple[str, ...], first: tuple[str, ...]
) -> None:
    link = Link("", "", "", "file")
    groups = [LinkGroup("", [replace(link, key=key) for key in keys])]
    assert tuple(one.key for one in shortcuts(groups)) == first
