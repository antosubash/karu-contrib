"""Published pages in a real browser: the blocks on each size of screen, and the header's menu."""

from __future__ import annotations

from typing import Any

import pytest
from browser_helpers import assert_mobile_first, import_playwright_async, launch_chromium
from karu import db
from karu.testing import live_server
from pages_app import app_options

from karu_contrib.pages import PagesPackage, anyone
from karu_contrib.pages.models import Page, PageMenu, SyncedBlock
from karu_contrib.pages.presets import starter_preset

pytestmark = pytest.mark.e2e

EDGE = "parseFloat(getComputedStyle(document.querySelector('.kp-hero-inner')).paddingLeft)"
SIZES = ((390, 844), (320, 640), (844, 390), (820, 1180), (1024, 768), (1280, 800))
TOO_SMALL = """() => [...document.querySelectorAll(
    ".kp-site-header :is(a, summary), .kp-site-footer a, main :is(a, button, input, summary)")]
    .filter(e => e.getClientRects().length && !e.closest("[aria-hidden]")
        && e.getBoundingClientRect().height < 43.5)
    .map(e => e.outerHTML.slice(0, 120))"""
# Whether the drawing is behind a word or a button of the hero.
OVERLAP = """() => {
    const box = document.querySelector(".kp-hero-kolam").getBoundingClientRect();
    return [...document.querySelectorAll(".kp-hero-copy *")].filter(e => {
        const range = document.createRange(); range.selectNodeContents(e);
        return [...range.getClientRects()].some(r =>
            r.left < box.right && r.right > box.left && r.top < box.bottom && r.bottom > box.top);
    }).length;
}"""


def block(kind: str, slots: dict[str, Any] | None = None, **props: Any) -> dict[str, Any]:
    return {"id": kind, "type": kind, "props": props, "slots": slots or {}}


def site() -> list[Any]:
    links = [
        {"id": f"m{at}", "label": label, "kind": "url", "url": f"/{label.lower()}", "children": []}
        for at, label in enumerate(("Services", "About", "Visit"))
    ]
    hero, cards, call = starter_preset("landing")
    hero["props"]["heading"] = "International veterinary organisations and their friends"
    form = block(
        "form",
        fields=[{"name": "email", "label": "Email", "kind": "email", "required": True}],
    )
    columns = block(
        "columns", {"col_1": [block("text", body="Write to us.")], "col_2": [form]}, count="2"
    )
    questions = block("faq", items=[{"question": "Can I visit?", "answer": "On Saturday."}])
    quote = block("quote", quote="It works.", author="Ada", align="center")
    inside = block("section", {"children": starter_preset("landing")[:1]})
    centered = starter_preset("landing")[:1]
    centered[0]["props"]["align"] = "center"
    header = [block("navbar", menu_slug="main", cta_label="Shop", cta_url="/shop")]
    footer = [block("footer", columns=[{"menu_slug": "main", "heading": "More"}])]
    return [
        Page(
            title="Home",
            slug="home",
            status="published",
            blocks=[hero, cards, quote, questions, columns, call],
        ),
        Page(title="Inside", slug="inside", status="published", blocks=[inside]),
        Page(title="Centered", slug="centered", status="published", blocks=centered),
        PageMenu(name="Main", slug="main", locale="en", description="", items=links),
        SyncedBlock(name="Header", slug="site-header", description="", blocks=header),
        SyncedBlock(name="Footer", slug="site-footer", description="", blocks=footer),
    ]


async def test_a_published_page_fits_every_screen(tmp_path: Any) -> None:
    playwright = import_playwright_async()
    expect = playwright.expect
    options = app_options(
        PagesPackage(can_edit=anyone), DB_URL=f"sqlite+aiosqlite:///{tmp_path / 'pages.sqlite'}"
    )
    async with live_server(options) as server, playwright.async_playwright() as pw:
        async with server.app.scope():
            await server.app.migrator().run()
            async with db.session() as session:
                session.add_all(site())
        browser = await launch_chromium(pw)
        page = await browser.new_page()
        for width, height in SIZES:
            await page.set_viewport_size({"width": width, "height": height})
            for path in ("home", "centered", "inside"):
                await page.goto(f"{server.url}/pages/{path}")
                await expect(page.locator(".kp-hero-kolam")).to_be_visible()
                assert await page.evaluate(OVERLAP) == 0, (path, width)
                assert await page.evaluate(EDGE) >= 16, (path, width)
                assert await page.evaluate(TOO_SMALL) == [], (path, width)
                if width < 400:
                    await assert_mobile_first(page)
                assert await page.evaluate(
                    "document.documentElement.scrollWidth <= window.innerWidth"
                )

        # The links are in the header on a wide screen, and behind its menu button on a phone.
        header = page.locator(".kp-site-header")
        await expect(header.get_by_role("link", name="About")).to_be_visible()
        await expect(header.locator(".kp-nav-mobile-toggle")).to_be_hidden()
        await page.set_viewport_size({"width": 390, "height": 844})
        await expect(header.get_by_role("link", name="About")).to_be_hidden()
        await header.locator(".kp-nav-mobile-toggle").click()
        await expect(header.get_by_role("link", name="About")).to_be_in_viewport()
        await browser.close()
