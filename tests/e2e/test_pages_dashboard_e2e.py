"""The builder's pages around the editor on screens of every size, in a real browser."""

from __future__ import annotations

import re
import socket
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import pytest
from browser_helpers import assert_mobile_first, import_playwright_async, launch_chromium
from karu import db
from karu.testing import live_server
from pages_app import PASSWORD, app_options, create_user

from karu_contrib.pages import PagesPackage, anyone
from karu_contrib.pages.models import FormSubmission, Page, PageMenu, PageRedirect, SyncedBlock

pytestmark = pytest.mark.e2e

SIZES = ((320, 640), (390, 844), (844, 390), (820, 1180), (1280, 800))
LONG = "Organisations of the international veterinary association and their appointments"
PAGES = (
    "",
    "/new",
    "/media",
    "/menus",
    "/menus/1/edit",
    "/menus/new",
    "/chrome",
    "/chrome/new",
    "/synced-blocks",
    "/synced-blocks/new",
    "/redirects",
    "/submissions",
    "/snapshots",
    "/import?check=1",
)


@pytest.fixture
async def builder(tmp_path: Path) -> AsyncGenerator[tuple[str, Any]]:
    """The address of the builder and a page of someone signed in to it."""
    playwright = import_playwright_async()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    options = app_options(
        PagesPackage(can_edit=anyone),
        DB_URL=f"sqlite+aiosqlite:///{tmp_path / 'pages.sqlite'}",
        APP_URL=f"http://127.0.0.1:{port}",
    )
    async with (
        live_server(options, port=port) as server,
        playwright.async_playwright() as pw,
    ):
        async with server.app.scope():
            await server.app.migrator().run()
            async with db.session() as session:
                session.add_all(
                    [
                        Page(title=LONG, slug="organisations/appointments", status="published"),
                        Page(title="About", slug="about"),
                        PageMenu(name="Main", slug="main", locale="en", items=[]),
                        SyncedBlock(name=LONG, slug="banner", description=LONG, blocks=[]),
                        PageRedirect(
                            locale="en", from_slug="old", to_slug="about", status_code=301
                        ),
                        FormSubmission(
                            form_id="f1", page_slug="contact", data={"message": LONG * 3}
                        ),
                    ]
                )
        await create_user(server)
        browser = await launch_chromium(pw)
        page = await (await browser.new_context(viewport={"width": 390, "height": 844})).new_page()
        await page.goto(f"{server.url}/builder/login")
        await assert_mobile_first(page)
        await page.fill("#email", "ada@example.com")
        await page.fill("#password", PASSWORD)
        await page.get_by_role("button", name="Sign in").click()
        await page.wait_for_url(re.compile("/builder$"))
        yield f"{server.url}/builder", page
        await browser.close()


async def test_every_page_fits_every_screen(builder: tuple[str, Any]) -> None:
    url, page = builder
    await page.goto(f"{url}/snapshots")
    await page.get_by_role("button", name="Snapshot all pages").click()
    for width, height in SIZES:
        await page.set_viewport_size({"width": width, "height": height})
        for path in PAGES:
            response = await page.goto(url + path)
            assert response.status == 200, path
            await assert_mobile_first(page)


async def test_the_options_of_a_page_and_the_menu_open_on_a_phone(
    builder: tuple[str, Any],
) -> None:
    url, page = builder
    expect = import_playwright_async().expect
    bar = page.get_by_role("navigation", name="Shortcuts")
    await bar.get_by_role("button", name="More").click()
    menu = page.get_by_role("navigation", name="Menu")
    await menu.get_by_role("link", name="Redirects").click()
    await expect(page.get_by_role("heading", level=1)).to_have_text("Redirects")

    await page.goto(url)
    await page.get_by_role("button", name="Options for About").click()
    sheet = page.get_by_role("dialog", name="About")
    await expect(sheet.get_by_role("link", name="Preview")).to_be_visible()
    await sheet.get_by_role("button", name="Duplicate").click()
    await page.goto(url)
    await expect(page.locator("tbody tr")).to_have_count(3)

    page.on("dialog", lambda dialog: dialog.accept())
    await page.get_by_role("button", name="Options for About", exact=True).click()
    await sheet.get_by_role("button", name="Delete").click()
    await expect(page.locator("tbody tr")).to_have_count(2)


async def test_a_menu_says_what_is_missing_and_saves(builder: tuple[str, Any]) -> None:
    url, page = builder
    expect = import_playwright_async().expect
    await page.goto(f"{url}/menus/1/edit")
    await page.get_by_role("button", name="Add link").click()
    await page.get_by_role("button", name="Save menu").click()
    label = page.get_by_label("Label")
    await expect(label).to_be_focused()
    await expect(page.locator(".wrong:visible")).to_have_text("Give this link a label.")
    await label.fill("Pricing")
    await page.get_by_role("button", name="Save menu").click()
    await expect(page.locator("#kp-menu-save-state")).to_have_text("Saved")
    await page.reload()
    await expect(label).to_have_value("Pricing")

    await page.get_by_text("Menu settings").click()
    await page.get_by_label("Name", exact=True).fill("")
    await page.get_by_role("button", name="Save menu").click()
    await expect(page.locator("#kp-menu-error")).to_be_in_viewport()
