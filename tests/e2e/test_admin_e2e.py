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
    people = Resource(User, title=User.name, can_edit=anyone)
    package = AdminPackage((people,), can_enter=anyone, can_operate=anyone)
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


@pytest.mark.parametrize(("width", "height"), [(390, 844), (320, 640)])
async def test_a_list_on_a_phone_has_a_row_to_tap_for_each_record(
    panel: tuple[str, Any], width: int, height: int
) -> None:
    url, page = panel
    await page.goto(f"{url}/data/users?sort=id")
    await assert_mobile_first(
        page, width=width, height=height, touch_selectors=(".search button", "thead a")
    )
    row = page.locator("tbody tr").first
    assert await row.locator("td:visible").count() == 3  # the name and two details
    assert "Ada" in await row.inner_text()
    box = await row.bounding_box()
    assert box["height"] >= 44
    # A record that the row names keeps its own link, which the one of the row doesn't cover.
    await (
        row.locator("td:visible")
        .nth(1)
        .evaluate("td => { td.innerHTML = '<a href=#owner>Ada</a>'; }")
    )
    await row.get_by_role("link", name="Ada").last.click()
    assert page.url.endswith("#owner")
    await page.mouse.click(box["x"] + box["width"] - 12, box["y"] + box["height"] - 6)
    await page.wait_for_url(f"{url}/data/users/show/1")


async def test_larger_screens_list_records_in_a_table(panel: tuple[str, Any]) -> None:
    url, page = panel
    await page.goto(f"{url}/data/users?sort=id")
    for width, height in ((820, 1180), (1280, 800)):
        await _fits(page, width, height)
        cells = page.locator("tbody tr").first.locator("td:visible")
        assert await cells.count() == await page.locator("th").count() > 3
        tops = {(await cell.bounding_box())["y"] for cell in await cells.all()}
        assert len(tops) == 1
    # The tables of other packages have no "rows", and their first cell lines up too.
    await page.locator(".rows").evaluate("box => box.classList.remove('rows')")
    left = "cell => getComputedStyle(cell).paddingInlineStart"
    assert await page.locator("td.open").first.evaluate(left) == "12px"


@pytest.mark.parametrize(("width", "height"), [(390, 844), (320, 400)])
async def test_save_stays_at_the_bottom_of_a_phone_and_covers_nothing(
    panel: tuple[str, Any], width: int, height: int
) -> None:
    url, page = panel
    await page.goto(f"{url}/data/users/edit/1")
    await assert_mobile_first(page, width=width, height=height, touch_selectors=(".save-bar *",))
    bar = page.locator(".save-bar")
    box = await bar.bounding_box()
    assert box["x"] == 0
    assert box["width"] == width
    assert box["y"] + box["height"] == pytest.approx(height, abs=1)
    fields = page.locator("main input:visible")
    for field in await fields.all():
        await page.evaluate("scrollTo(0, 0)")
        await field.focus()
        shown = await field.bounding_box()
        assert shown["y"] + shown["height"] <= (await bar.bounding_box())["y"]
    await page.fill("#field-name", "Ada Lovelace")
    await bar.get_by_role("button", name="Save").click()
    await page.get_by_role("heading", name="Ada Lovelace").wait_for()

    await page.goto(f"{url}/data/users/edit/1")
    await _fits(page, 1280, 800)
    last, box = await fields.last.bounding_box(), await bar.bounding_box()
    assert last["y"] + last["height"] < box["y"] < last["y"] + last["height"] + 60
    write_box = await page.locator("form.edit .write").bounding_box()
    side_box = await page.locator("form.edit .side").bounding_box()
    assert side_box["x"] >= write_box["x"] + write_box["width"]
    assert side_box["x"] + side_box["width"] <= 1280
    assert await page.locator("form.edit .side").get_by_role("heading", name="Details").is_visible()

    await _fits(page, 390, 844)
    phone_write = await page.locator("form.edit .write").bounding_box()
    phone_side = await page.locator("form.edit .side").bounding_box()
    assert phone_side["y"] >= phone_write["y"] + phone_write["height"]
