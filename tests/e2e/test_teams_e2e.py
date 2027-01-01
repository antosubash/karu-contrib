"""The pages where members use their teams, on screens of every size, in a real browser."""

from __future__ import annotations

import re
from collections.abc import AsyncGenerator
from dataclasses import replace
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from browser_helpers import assert_mobile_first, import_playwright_async, launch_chromium
from karu import db
from karu.brand import Brand
from karu.testing import MailFake, live_server
from member_app import page_options
from teams_app import User
from teams_models import TEAM_ROLES

from karu_contrib.teams import TeamsPackage, add_member, create_team, invite

pytestmark = pytest.mark.e2e

PASSWORD = "a long password"
LONG = "an-unusually-long-address-for-a-person@animals.example.com"
SIZES = ((320, 640), (390, 844), (844, 390), (820, 1180), (1280, 800))


class Site(NamedTuple):
    """An app, a browser page of a team's owner, the team, and the token of an invitation to it."""

    url: str
    page: Any
    team: str
    token: str


@pytest.fixture
async def site(tmp_path: Path) -> AsyncGenerator[Site]:
    package = TeamsPackage(
        team_roles=TEAM_ROLES, links=(("Notes", "/notes"), ("Appointment reminders", "/reminders"))
    )
    options = replace(
        page_options(package, DB_URL=f"sqlite+aiosqlite:///{tmp_path / 'teams.sqlite'}"),
        brand=Brand(name="Northstar Veterinary Practice"),
    )
    async with live_server(options) as server:
        await server.app.migrator().run()
        async with server.app.scope():
            password = await server.app.hasher.make(PASSWORD)
            people = {
                "Priya Raman": "priya@example.com",
                "Tomás Silva": LONG,
                "Amina Yusuf": "amina@example.com",
                "Mei Lin": "mei@example.com",
            }
            users = [
                User(name=name, email=email, password=password, is_verified=True)
                for name, email in people.items()
            ]
            async with db.session() as session:
                session.add_all(users)
            team = await create_team(users[0], "Harbor crew")
            await create_team(users[0], "Night shift at the Gothenburg harbor")
            await add_member(team, users[1], "admin")
            await add_member(team, users[2], "viewer")
            with MailFake(server.app.mail) as mail:
                await invite(team, "mei@example.com", "viewer", by=users[0])
                await server.app.wait_background()
                text = mail.queued_messages()[0].text or ""
            found = re.search(r"token=(\S+)", text)
            assert found is not None
        async with import_playwright_async().async_playwright() as pw:
            browser = await launch_chromium(pw)
            page = await browser.new_page()
            await log_in(page, server.url, "priya@example.com")
            yield Site(server.url, page, team.slug, found[1])
            await browser.close()


async def log_in(page: Any, url: str, email: str) -> None:
    await page.goto(f"{url}/login")
    token = await page.locator("[name=_token]").input_value()
    form = {"_token": token, "email": email, "password": PASSWORD}
    answer = await page.request.post(f"{url}/login", form=form, headers={"origin": url})
    assert answer.ok


async def _fits(page: Any, width: int, height: int) -> None:
    await page.set_viewport_size({"width": width, "height": height})
    assert await page.evaluate("document.documentElement.scrollWidth") <= width


async def test_every_page_fits_every_screen(site: Site) -> None:
    url, page, slug, token = site
    team = f"{url}/teams/{slug}"
    for address in (
        *(f"{url}/teams", f"{url}/teams/new", f"{team}/members", f"{team}/members/edit?user=2"),
        *(f"{team}/invitations/new", f"{team}/settings", f"{team}/settings/delete"),
        f"{url}/join?token={token}",
    ):
        answer = await page.goto(address)
        assert answer.status == 200, address
        for width, height in SIZES:
            await _fits(page, width, height)
        targets = (".teams-button", "a.teams-row", ".teams-tabs a", ".teams-back a", ".bar a")
        shown = [one for one in targets if await page.locator(one).count()]
        await assert_mobile_first(page, touch_selectors=tuple(shown))
        assert await page.locator("h1").count() == 1


async def test_the_menu_is_a_bar_then_a_rail_then_a_sidebar(site: Site) -> None:
    url, page, *_rest = site
    await page.goto(f"{url}/teams")
    await _fits(page, 320, 640)
    bar, menu = page.locator(".bar"), page.locator("#teams-nav")
    assert await bar.locator("li span").all_inner_texts() == ["Dashboard", "Notes", "Teams", "More"]
    await bar.get_by_role("button", name="More").click()
    assert await menu.get_by_role("link", name="Appointment reminders").is_visible()
    assert await menu.get_by_role("button", name="Log out").is_visible()
    close = menu.get_by_role("button", name="Close")
    assert (await close.bounding_box())["height"] >= 44
    await close.click()
    for width, height, widest in ((820, 1180, 100), (844, 390, 100), (1280, 800, 260)):
        await _fits(page, width, height)
        assert not await bar.is_visible()
        box, main = await menu.bounding_box(), await page.locator("main").bounding_box()
        assert box["width"] <= widest
        assert main["x"] >= box["x"] + box["width"]


async def test_an_invitation_is_a_door(site: Site) -> None:
    url, page, slug, token = site
    await page.context.clear_cookies()
    await log_in(page, url, "mei@example.com")
    await page.goto(f"{url}/join?token={token}")
    assert await page.locator("nav").count() == 0
    await _fits(page, 390, 844)
    panel, sheet = page.locator(".teams-top"), page.locator("main")
    above, below = await panel.bounding_box(), await sheet.bounding_box()
    assert above["y"] == 0
    assert below["y"] > above["height"] / 2
    join = page.get_by_role("button", name="Join the team")
    assert (await join.bounding_box())["width"] == 390 - 32
    await _fits(page, 1280, 800)
    beside = await sheet.bounding_box()
    assert beside["x"] == (await panel.bounding_box())["width"] == 640
    await join.click()
    await page.wait_for_url(f"{url}/teams/{slug}/members")
    await page.get_by_role("status").get_by_text("You are in the team Harbor crew now.").wait_for()
