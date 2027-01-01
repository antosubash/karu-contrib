"""The public lists and articles on screens of every size, in a real browser."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from browser_helpers import assert_mobile_first, import_playwright_async, launch_chromium
from content_app import app_options
from karu import db
from karu.brand import Brand
from karu.dates import now
from karu.testing import live_server

from karu_contrib.content.models import ContentEntry, ContentTag
from karu_contrib.pages.presets import starter_preset

pytestmark = pytest.mark.e2e

SIZES = ((320, 640), (390, 844), (844, 390), (820, 1180), (1280, 800))
TITLE = "What to bring to your first appointment at the international veterinary practice"
TEXT = "## Before you leave\n\nBring the **vaccination pass**.\n\n| A | B |\n|---|---|\n| 1 | 2 |\n"
TOO_SMALL = """() => [...document.querySelectorAll(
    "header a, .kc-pills a, .kc-back a, .kc-card h2 a, main :is(button, input:not([tabindex]))")]
    .filter(part => part.getBoundingClientRect().height < 43.5).map(part => part.outerHTML)"""


async def test_the_list_and_an_article_fit_every_screen(tmp_path: Path) -> None:
    playwright = import_playwright_async()
    options = app_options(extra_env={"DB_URL": f"sqlite+aiosqlite:///{tmp_path / 'c.sqlite'}"})
    options = replace(options, brand=Brand(name="Northstar Veterinary Practice"))
    async with live_server(options) as server, playwright.async_playwright() as pw:
        async with server.app.scope():
            await server.app.migrator().run()
            async with db.session() as session:
                session.add_all(
                    [
                        ContentEntry(
                            collection_slug="articles",
                            title="Built in the page builder",
                            slug="built",
                            locale="en",
                            summary="",
                            body_markdown="",
                            body_format="blocks",
                            blocks=starter_preset("landing"),
                            status="published",
                            published_at=now(),
                        ),
                        ContentTag(name="Checklists", slug="checklists", description=""),
                        *(
                            ContentEntry(
                                collection_slug="articles",
                                title=title,
                                slug=slug,
                                locale="en",
                                summary="A short list for the day before.",
                                body_markdown=TEXT,
                                status="published",
                                published_at=now(),
                            )
                            for slug, title in (("first", TITLE), ("hours", "Opening hours"))
                        ),
                    ]
                )
        browser = await launch_chromium(pw)
        page = await browser.new_page()
        for path in ("articles", "articles/first", "articles/built"):
            response = await page.goto(f"{server.url}/{path}")
            assert response.status == 200
            await playwright.expect(page.get_by_label("Email address")).to_be_visible()
            for width, height in SIZES:
                await assert_mobile_first(page, width=width, height=height)
                assert await page.evaluate(TOO_SMALL) == [], (path, width)
        # The rules for plain elements stay below those of the blocks, which know their background.
        await page.locator(".kp-cta a").focus()
        await page.keyboard.press("Shift+Tab")
        await page.keyboard.press("Tab")
        title, ring, text = await page.evaluate(
            """() => [getComputedStyle(document.querySelector(".kp-cta-title")).fontSize,
                getComputedStyle(document.activeElement).outlineColor,
                getComputedStyle(document.querySelector(".kp-cta")).color]"""
        )
        assert title == "32px"
        assert ring == text, "the ring is visible on the accent"
        await browser.close()
