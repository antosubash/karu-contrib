"""Real-browser tests of the editor's layout: sheets on a phone, panels on larger screens."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from browser_helpers import assert_mobile_first, import_playwright_async, launch_chromium
from karu import db
from karu.testing import live_server
from pages_app import PASSWORD, app_options, create_user

from karu_contrib.pages import PagesPackage, anyone
from karu_contrib.pages.models import Page

pytestmark = pytest.mark.e2e

LONG = "Opening hours of the whole organisation and everything we do in summer"
PHONE, TABLET, DESKTOP = (390, 844), (820, 1180), (1280, 800)
# What a person can press outside of the page on the canvas, but is smaller than a finger or cut.
TOO_SMALL = """() => [...document.querySelectorAll("#kp-editor :is(button, a, input, select)")]
  .filter((el) => el.checkVisibility() && !el.closest("#kp-canvas-root"))
  .filter((el) => !(el.type === "checkbox"))
  .map((el) => [el.id || el.title || el.textContent.trim(), el.getBoundingClientRect()])
  .filter(([, box]) => box.width < 44 || box.height < 44 || box.left < 0 || box.right > innerWidth)
  .map(([name, box]) => `${name} ${box.width}x${box.height} at ${box.left}`)"""


@pytest.fixture
async def editor(tmp_path: Any) -> AsyncIterator[Any]:
    options = app_options(
        PagesPackage(can_edit=anyone), DB_URL=f"sqlite+aiosqlite:///{tmp_path / 'p.sqlite'}"
    )
    playwright = import_playwright_async()
    async with live_server(options) as server, playwright.async_playwright() as pw:
        async with server.app.scope():
            await server.app.migrator().run()
            async with db.session() as session:
                blocks = [
                    {"id": "first", "type": "heading", "props": {"text": "First"}},
                    {"id": "second", "type": "heading", "props": {"text": "Second"}},
                ]
                session.add(
                    Page(
                        title=LONG,
                        slug="opening-hours",
                        status="published",
                        blocks=blocks,
                        published_blocks=[],
                    )
                )
        await create_user(server)
        browser = await launch_chromium(pw)
        page = await (await browser.new_context(reduced_motion="reduce")).new_page()
        await page.goto(f"{server.url}/builder/login")
        await page.fill("#email", "ada@example.com")
        await page.fill("#password", PASSWORD)
        await page.click("button[type=submit]")
        await page.wait_for_url("**/builder")
        await _open(page, server.url, PHONE)
        yield page
        await browser.close()


async def _open(page: Any, url: str, size: tuple[int, int]) -> None:
    await page.set_viewport_size({"width": size[0], "height": size[1]})
    await page.goto(f"{url}/builder/1/edit")
    await page.wait_for_selector("[data-palette-type=text]", state="attached")


async def _order(page: Any) -> list[str]:
    return await page.locator("#kp-canvas-root .kp-canvas-block").evaluate_all(
        "blocks => blocks.map((block) => block.dataset.blockId)"
    )


@pytest.mark.parametrize("size", [(320, 640), PHONE, (844, 390), TABLET, (1024, 768), DESKTOP])
async def test_the_editor_fits_the_screen(editor: Any, size: tuple[int, int]) -> None:
    await assert_mobile_first(editor, width=size[0], height=size[1])
    assert await editor.evaluate(TOO_SMALL) == []
    await editor.locator("[data-block-id=second]").click()
    assert await editor.evaluate(TOO_SMALL) == []
    title = await editor.locator("#kp-toolbar-title").bounding_box()
    assert title["width"] >= 60


async def test_a_phone_edits_a_block_with_the_tools_below_the_page(editor: Any) -> None:
    expect = import_playwright_async().expect
    tools = editor.get_by_role("toolbar", name="Selected block")
    await expect(tools).to_be_hidden()
    await editor.locator("[data-block-id=second]").click()
    await expect(tools).to_contain_text("Heading")
    await expect(editor.locator("#kp-inspector")).to_be_hidden()
    await expect(tools.get_by_role("button", name="Move down")).to_be_disabled()

    await tools.get_by_role("button", name="Move up").click()
    await expect(editor.locator(".kp-canvas-block").first).to_have_attribute(
        "data-block-id", "second"
    )
    await expect(tools.get_by_role("button", name="Move up")).to_be_disabled()
    await expect(tools.get_by_role("button", name="Move down")).to_be_focused()

    await tools.get_by_role("button", name="Settings").click()
    sheet = editor.locator("#kp-inspector")
    await expect(sheet).to_be_focused()
    await sheet.get_by_label("Heading text").fill("Changed")
    await expect(editor.locator("[data-block-id=second]")).to_contain_text("Changed")
    # The block that is edited stays in sight above the sheet.
    block = await editor.locator("[data-block-id=second]").bounding_box()
    assert block["y"] + block["height"] <= (await sheet.bounding_box())["y"]
    await sheet.get_by_role("button", name="Close").click()
    await expect(sheet).to_be_hidden()
    await expect(tools.get_by_role("button", name="Settings")).to_be_focused()

    await tools.get_by_role("button", name="Delete").click()
    await expect(editor.locator(".kp-canvas-block")).to_have_count(1)
    await expect(editor.locator("[data-block-id=first]")).to_be_focused()
    await editor.get_by_role("button", name="Undo").click()
    await expect(editor.locator(".kp-canvas-block")).to_have_count(2)


async def test_the_order_changes_without_dragging(editor: Any) -> None:
    expect = import_playwright_async().expect
    bar = editor.get_by_role("group", name="Tools")
    order = bar.get_by_role("button", name="Order")
    await order.click()
    await expect(order).to_have_attribute("aria-expanded", "true")
    await expect(bar.get_by_role("button", name="Settings")).to_have_attribute(
        "aria-expanded", "false"
    )
    down = editor.locator("#kp-move-down-first")
    await down.focus()
    await editor.keyboard.press("Enter")
    await expect(editor.locator(".kp-canvas-block").first).to_have_attribute(
        "data-block-id", "second"
    )
    # The button is off now, so the focus is on the name of the block that moved.
    await expect(editor.locator("#kp-layer-first")).to_be_focused()
    assert await _order(editor) == ["second", "first"]
    await editor.keyboard.press("Escape")
    await expect(editor.locator("#kp-inspector")).to_be_hidden()
    await expect(order).to_be_focused()


async def test_larger_screens_have_the_panels_beside_the_page(editor: Any) -> None:
    expect = import_playwright_async().expect
    palette, inspector = editor.locator("#kp-palette"), editor.locator("#kp-inspector")
    await expect(palette).to_be_hidden()
    await editor.set_viewport_size({"width": TABLET[0], "height": TABLET[1]})
    await expect(palette).to_be_visible()
    await expect(inspector).to_be_hidden()
    await editor.set_viewport_size({"width": DESKTOP[0], "height": DESKTOP[1]})
    await expect(inspector).to_be_visible()
    await editor.locator("[data-block-id=second]").click()
    await expect(editor.get_by_role("toolbar", name="Selected block")).to_be_hidden()
    await editor.get_by_role("button", name="Move up: Heading").last.click()
    await expect(editor.locator(".kp-canvas-block").first).to_have_attribute(
        "data-block-id", "second"
    )
    await editor.get_by_role("button", name="Components").click()
    await expect(palette).to_be_hidden()
    wrap = await editor.locator("#content").bounding_box()
    assert wrap["x"] == 0 and wrap["width"] >= 900
