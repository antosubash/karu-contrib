"""The admin panel on screens of every size, in a real browser."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import pytest
from admin_app import PASSWORD, User, app_options
from browser_helpers import (
    assert_mobile_first,
    import_playwright_async,
    launch_chromium,
    under_a_notch,
)
from karu import db
from karu.testing import live_server

from karu_contrib.admin import AdminPackage, Resource, anyone

pytestmark = pytest.mark.e2e


@pytest.fixture
async def panel(tmp_path: Path) -> AsyncGenerator[tuple[str, Any]]:
    """The address of a panel with twenty users, and a page of someone who is signed in to it."""
    package = AdminPackage((Resource(User),), can_enter=anyone, can_operate=anyone)
    options = app_options(
        package,
        APP_NAME="Northstar Veterinary Practice",
        DB_URL=f"sqlite+aiosqlite:///{tmp_path / 'admin.sqlite'}",
    )
    async with live_server(options) as server:
        await server.app.migrator().run()
        async with server.app.scope():
            password = await server.app.hasher.make(PASSWORD)
            async with db.session() as session:
                for name in ("Ada", *(f"User{n}" for n in range(19))):
                    email = f"{name.lower()}@example.com"
                    session.add(User(name=name, email=email, password=password))
        async with import_playwright_async().async_playwright() as pw:
            browser = await launch_chromium(pw)
            page = await browser.new_page()
            url = f"{server.url}/admin"
            await page.goto(f"{url}/login")
            await page.fill("#email", "ada@example.com")
            await page.fill("#password", PASSWORD)
            await page.click("button[type=submit]")
            await page.wait_for_url(url)
            yield url, page
            await browser.close()


async def _fits(page: Any, width: int, height: int) -> None:
    await page.set_viewport_size({"width": width, "height": height})
    assert await page.evaluate("document.documentElement.scrollWidth") <= width


@pytest.mark.parametrize(("width", "height"), [(390, 844), (320, 640)])
async def test_a_phone_has_a_bar_that_opens_the_whole_menu(
    panel: tuple[str, Any], width: int, height: int
) -> None:
    url, page = panel
    await assert_mobile_first(
        page, width=width, height=height, touch_selectors=(".bar a", ".bar button")
    )
    bar, menu = page.locator(".bar"), page.locator("#admin-nav")
    assert await bar.locator("li span").all_inner_texts() == ["Overview", "Users", "Jobs", "More"]
    assert not await menu.is_visible()
    await bar.get_by_role("button", name="More").click()
    assert await page.evaluate("document.documentElement.scrollWidth") <= width
    assert await menu.get_by_role("button", name="Sign out").is_visible()
    await menu.get_by_role("button", name="Close").click()
    assert not await menu.is_visible()
    await bar.get_by_role("link", name="Users").click()
    await page.wait_for_url(f"{url}/data/users")

    # Neither the end of the page nor the focus is behind the bar.
    top = (await bar.bounding_box())["y"]
    links = page.locator("main a")
    await links.last.focus()
    for _ in range(await links.count()):
        box = await page.evaluate("document.activeElement.getBoundingClientRect().toJSON()")
        if await page.evaluate("document.querySelector('main').contains(document.activeElement)"):
            assert box["bottom"] <= top
        await page.keyboard.press("Shift+Tab")
    await page.evaluate("scrollTo(0, document.body.scrollHeight)")
    last = await page.locator("main > :last-child").bounding_box()
    assert last["y"] + last["height"] <= top


async def test_larger_screens_have_a_rail_and_a_sidebar(panel: tuple[str, Any]) -> None:
    _url, page = panel
    menu = page.locator("#admin-nav")
    for width, height, widest in ((820, 1180, 100), (844, 390, 100), (1280, 800, 260)):
        await _fits(page, width, height)
        assert not await page.locator(".bar").is_visible()
        box, main = await menu.bounding_box(), await page.locator("main").bounding_box()
        assert box["width"] <= widest
        assert main["x"] >= box["x"] + box["width"]
        assert (await menu.get_by_role("link", name="Jobs").bounding_box())["height"] >= 44
        sign_out = menu.get_by_role("button", name="Sign out")
        await sign_out.scroll_into_view_if_needed()
        assert (await sign_out.bounding_box())["y"] < height


async def test_a_phone_that_is_turned_while_the_menu_is_open(panel: tuple[str, Any]) -> None:
    _url, page = panel
    await _fits(page, 390, 844)
    await page.get_by_role("button", name="More").click()
    for width, height in ((844, 390), (1280, 800)):
        await _fits(page, width, height)
        menu = await page.locator("#admin-nav").bounding_box()
        main = await page.locator("main").bounding_box()
        assert main["x"] >= menu["x"] + menu["width"] > 90
        assert main["width"] > width / 2


async def test_a_long_name_and_right_to_left_keep_the_bar_low(panel: tuple[str, Any]) -> None:
    _url, page = panel
    await _fits(page, 320, 640)
    before = (await page.locator(".bar").bounding_box())["height"]
    await (
        page.locator(".bar li span")
        .nth(1)
        .evaluate("label => { label.textContent = 'Appointment reminder templates'; }")
    )
    assert (await page.locator(".bar").bounding_box())["height"] == before
    await page.evaluate("document.documentElement.dir = 'rtl'")
    await _fits(page, 320, 640)
    await _fits(page, 1280, 800)
    menu = await page.locator("#admin-nav").bounding_box()
    assert menu["x"] + menu["width"] == 1280


async def test_the_menu_stays_clear_of_a_notch(panel: tuple[str, Any]) -> None:
    _url, page = panel
    await _fits(page, 844, 390)
    await under_a_notch(page, left=47, right=47)
    assert (await page.locator("#admin-nav li a").first.bounding_box())["x"] >= 47
    main = page.locator("main > h1")
    box = await main.bounding_box()
    assert box["x"] + box["width"] <= 844 - 47
    await _fits(page, 390, 844)
    await under_a_notch(page, top=47, bottom=34)
    assert (await page.locator(".top .brand").bounding_box())["y"] >= 47
    bar = await page.locator(".bar a").first.bounding_box()
    assert bar["y"] + bar["height"] <= 844 - 34
