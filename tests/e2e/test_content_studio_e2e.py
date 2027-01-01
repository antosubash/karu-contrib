"""The content studio on screens of every size, in a real browser."""

from __future__ import annotations

import socket
from collections.abc import AsyncGenerator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from browser_helpers import assert_mobile_first, import_playwright_async, launch_chromium
from content_app import User, app_options
from karu import db
from karu.brand import Brand
from karu.dates import now
from karu.testing import live_server

from karu_contrib.content.models import (
    ContentEntry,
    ContentTag,
    NewsletterIssue,
    Subscriber,
)
from karu_contrib.content.snapshots import snapshot_all_entries

pytestmark = pytest.mark.e2e

PASSWORD = "secret-pass-123"
SIZES = ((320, 640), (390, 844), (844, 390), (820, 1180), (1280, 800))
LONG = "What to bring to your first appointment at the international veterinary practice"
TEXT = "## Before you leave home\n\nBring the **vaccination pass**.\n\n- A blanket\n- A lead\n"


def _entry(title: str, slug: str, status: str = "draft", **more: Any) -> ContentEntry:
    published = now() if status == "published" else None
    return ContentEntry(
        collection_slug="articles",
        title=title,
        slug=slug,
        locale="en",
        summary="A short list.",
        body_markdown=TEXT,
        status=status,
        published_at=published,
        **more,
    )


@pytest.fixture
async def studio(tmp_path: Path) -> AsyncGenerator[tuple[str, Any]]:
    """The address of a studio with some entries and issues, and the page of an editor."""
    database = f"sqlite+aiosqlite:///{tmp_path / 'studio.sqlite'}"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    # The forms post to APP_URL, and the page may only send them to its own address.
    env = {"APP_URL": f"http://127.0.0.1:{port}", "SESSION_SECURE_COOKIE": "false"}
    options = app_options(extra_env={"DB_URL": database, **env})
    options = replace(options, brand=Brand(name="Northstar Veterinary Practice"))
    async with live_server(options, port=port) as server:
        await server.app.migrator().run()
        async with server.app.scope():
            later = now() + timedelta(days=9)
            password = await server.app.hasher.make(PASSWORD)
            async with db.session() as session:
                session.add_all(
                    [
                        User(name="Ada Editor", email="editor@example.com", password=password),
                        _entry(LONG, "first-appointment-checklist", "published"),
                        _entry(
                            "Winter opening hours",
                            "winter-hours",
                            publish_at=later,
                        ),
                        _entry("Meet Dr. Okafor", "meet-dr-okafor"),
                        ContentTag(name="Checklists", slug="checklists", description="Short lists"),
                        NewsletterIssue(
                            subject="The winter letter", body_markdown=TEXT, status="draft"
                        ),
                        Subscriber(
                            email="reader.with.a.very.long.address@example.com", status="confirmed"
                        ),
                    ]
                )
            await snapshot_all_entries(note="Before the move")
        async with import_playwright_async().async_playwright() as pw:
            browser = await launch_chromium(pw)
            page = await browser.new_page()
            url = f"{server.url}/content-studio"
            await page.goto(f"{url}/login")
            await page.fill("#email", "editor@example.com")
            await page.fill("#password", PASSWORD)
            await page.click("button[type=submit]")
            await page.wait_for_url(url)
            yield url, page
            await browser.close()


async def _fits(page: Any, width: int, height: int) -> None:
    await page.set_viewport_size({"width": width, "height": height})
    assert await page.evaluate("document.documentElement.scrollWidth") <= width


async def test_every_page_fits_every_screen(studio: tuple[str, Any]) -> None:
    url, page = studio
    for path in (
        *("", "/entries/new", "/entries/1/edit", "/entries/3/edit", "/entries/1/delete"),
        *("/tags", "/snapshots", "/subscribers", "/issues", "/issues/new", "/issues/1/edit"),
        *("/issues/1", "/issues/1/send"),
    ):
        answer = await page.goto(url + path)
        assert answer.status == 200, path
        assert await page.locator("h1").count() == 1
        for width, height in SIZES:
            await _fits(page, width, height)
        targets = (
            *(".kinds a", ".content button:not(.unseen)", ".content .button", ".crumb a"),
            *(".bar a", "summary", "a.danger"),
        )
        shown = [one for one in targets if await page.locator(f"{one}:visible").count()]
        await assert_mobile_first(page, touch_selectors=tuple(f"{one}:visible" for one in shown))


async def test_a_phone_writes_and_publishes_an_entry(studio: tuple[str, Any]) -> None:
    url, page = studio
    await _fits(page, 390, 844)
    await page.goto(url)
    await page.get_by_role("link", name="New Article").click()
    await page.get_by_label("Title").fill("Puppies at the door")
    await page.get_by_label("Markdown body").fill("Come and **see** them.")
    # Saving and publishing stay in reach, whatever the page is scrolled to.
    publish = page.get_by_role("button", name="Publish")
    box = await publish.bounding_box()
    assert box["y"] + box["height"] <= 844
    # A field in a folded card that the browser refuses is shown.
    await page.get_by_text("Tags and language").click()
    await page.get_by_label("Language").fill("")
    await page.get_by_text("Tags and language").click()
    await publish.click()
    assert await page.get_by_label("Language").is_visible()
    await page.get_by_label("Language").fill("en")
    await publish.click()
    await page.get_by_role("status").get_by_text("Published.").wait_for()
    await page.get_by_role("link", name="View live").wait_for()
    await page.get_by_text("More actions").click()
    await page.get_by_role("button", name="Unpublish").click()
    await page.get_by_role("status").get_by_text("Unpublished.").wait_for()


async def test_a_wide_screen_has_the_cards_open_beside_the_text(studio: tuple[str, Any]) -> None:
    url, page = studio
    await _fits(page, 1280, 800)
    await page.goto(f"{url}/entries/3/edit")
    text = await page.get_by_label("Markdown body").bounding_box()
    slug = await page.get_by_label("Slug").bounding_box()
    assert slug["x"] >= text["x"] + text["width"]
    await page.goto(url)
    for link in await page.locator(".row-links a").all():
        assert (await link.bounding_box())["height"] >= 44
