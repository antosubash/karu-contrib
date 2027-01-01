"""The analytics on screens of every size, in a real browser."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from browser_helpers import assert_mobile_first, import_playwright_async, launch_chromium
from karu import Options
from karu.brand import Brand
from karu.config.env import read_testing_env
from karu.dates import now
from karu.testing import live_server

from karu_contrib.analytics import AnalyticsPackage, flush
from karu_contrib.analytics.buffer import OperationEvent, PageVisitEvent
from karu_contrib.analytics.privacy import key_hash_of
from karu_contrib.analytics.store import record_batch

pytestmark = pytest.mark.e2e

SIZES = ((320, 640), (390, 844), (844, 390), (820, 1180), (1280, 800))
LONG = "/organisations/international-veterinary-association/appointments/reminders/2027"


def _visits() -> list[PageVisitEvent]:
    places = (("/", "news.ycombinator.com"), ("/pricing", ""), (LONG, "www.example.org"))
    return [
        PageVisitEvent(
            path=path,
            route=path,
            referrer=referrer,
            utm_source="newsletter" if referrer else "",
            utm_campaign="schedule" if referrer else "",
            device="Mobile" if day % 2 else "Desktop",
            browser="Firefox" if day % 3 else "Safari",
            os_name="Android",
            locale="de-at",
            duration_ms=12.5 * day,
            visitor_hash=key_hash_of(str(visitor)),
            occurred_at=now() - timedelta(days=day),
        )
        for day in range(7)
        for path, referrer in places
        for visitor in range(day + 2)
    ]


def _operations() -> list[OperationEvent]:
    kinds = (("http", f"GET {LONG}", 31.0), ("job", "SendReminders", 1400.0))
    return [
        OperationEvent(
            category=category,
            name=name,
            value=value,
            is_error=number == 3,
            occurred_at=now() - timedelta(days=day),
        )
        for day in range(7)
        for category, name, value in (*kinds, ("custom", "checkout.completed", 42.0))
        for number in range(day + 1)
    ]


@pytest.fixture
async def analytics(tmp_path: Path) -> AsyncGenerator[tuple[str, Any]]:
    """The address of the analytics of an app that was used for a week, and a browser page."""
    options = Options(
        env=read_testing_env(
            {"APP_ENV": "local", "DB_URL": f"sqlite+aiosqlite:///{tmp_path / 'analytics.sqlite'}"}
        ),
        packages=(AnalyticsPackage(),),
        brand=Brand(name="Northstar Veterinary Practice"),
    )
    async with live_server(options) as server:
        await server.app.migrator().run()
        async with server.app.scope():
            await record_batch(_visits(), _operations())
            await flush()
        async with import_playwright_async().async_playwright() as pw:
            browser = await launch_chromium(pw)
            page = await browser.new_page()
            yield f"{server.url}/analytics", page
            await browser.close()


@pytest.mark.parametrize(
    ("path", "controls"),
    [
        ("", ("main button", "main nav a")),
        ("/pages", ("main nav a",)),
        ("/operations", ("main nav a",)),
        ("/settings", ("main button:visible", "main summary")),
    ],
)
async def test_every_page_fits_every_screen(
    analytics: tuple[str, Any], path: str, controls: tuple[str, ...]
) -> None:
    url, page = analytics
    for width, height in SIZES:
        await page.set_viewport_size({"width": width, "height": height})
        await page.goto(url + path)
        await assert_mobile_first(
            page,
            width=width,
            height=height,
            touch_selectors=controls,
        )
        assert await page.locator("h1").count() == 1


async def test_a_phone_moves_between_the_pages(analytics: tuple[str, Any]) -> None:
    url, page = analytics
    expect = import_playwright_async().expect
    await page.set_viewport_size({"width": 390, "height": 844})
    await page.goto(url)
    await page.get_by_role("link", name="30 days").click()
    await expect(page.get_by_role("link", name="30 days")).to_have_attribute("aria-current", "page")
    # A kind keeps the time, and the other times keep the kind.
    await page.get_by_role("link", name="Jobs").click()
    await expect(page.get_by_role("heading", level=1)).to_have_text("Operations")
    await expect(page.get_by_role("link", name="30 days")).to_have_attribute("aria-current", "page")
    await page.get_by_role("link", name="7 days").click()
    await expect(page.get_by_role("link", name="Jobs")).to_have_attribute("aria-current", "page")
    await expect(page.locator("tbody tr")).to_have_count(1)
    await expect(page.locator("tbody tr")).to_contain_text("SendReminders")
    await expect(page.locator("tbody tr")).to_contain_text("1.4 s")
    bar = page.get_by_role("navigation", name="Shortcuts")
    await bar.get_by_role("button", name="More").click()
    menu = page.get_by_role("navigation", name="Menu")
    await menu.get_by_role("link", name="Settings").click()
    await expect(page.get_by_role("heading", level=1)).to_have_text("Settings")


async def test_recording_is_paused_and_a_setting_is_saved(analytics: tuple[str, Any]) -> None:
    url, page = analytics
    expect = import_playwright_async().expect
    await page.goto(url)
    await page.get_by_role("button", name="Pause").click()
    await expect(page.get_by_role("status")).to_have_text("Recording is paused.")
    await page.goto(f"{url}/settings")
    await expect(page.get_by_text("nothing new is added here")).to_be_visible()
    days = page.get_by_label("Retention (days)", exact=True)
    await days.fill("0")
    await page.get_by_role("button", name="Save: Retention (days)").click()
    await expect(page.get_by_role("alert")).to_contain_text("between 1 and 3650")
    await days.fill("30")
    await page.get_by_role("button", name="Save: Retention (days)").click()
    await expect(page.get_by_role("status")).to_have_text("Retention (days) was saved.")
    await expect(days).to_have_value("30")
    await page.get_by_role("button", name="Reset: Retention (days)").click()
    await expect(days).to_have_value("90")


async def test_what_a_visitor_sends_is_not_translated(analytics: tuple[str, Any]) -> None:
    url, page = analytics
    expect = import_playwright_async().expect
    await page.goto(f"{url}/pages")
    # "schedule" is also the name of a kind of operation, which reads "Scheduled tasks".
    await expect(page.get_by_text("schedule", exact=True)).to_be_visible()
