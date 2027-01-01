"""The monitor on screens of every size, in a real browser."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from admin_app import PASSWORD, app_options
from browser_helpers import assert_mobile_first, import_playwright_async, launch_chromium
from karu import Options, Routes, db
from karu.brand import Brand
from karu.config import read_testing_env
from karu.dates import now
from karu.routing import Router
from karu.testing import live_server
from karu.web import Request, Response, text

from karu_contrib.admin import AdminPackage, anyone
from karu_contrib.monitor import MonitorPackage
from karu_contrib.monitor.admin import monitor_admin_pages
from karu_contrib.monitor.aggregates import record_batch_aggregates
from karu_contrib.monitor.recorder import PendingEntry

pytestmark = pytest.mark.e2e

SIZES = ((320, 640), (390, 844), (844, 390), (820, 1180), (1280, 800))
LONG = "GET /organisations/international-veterinary-association/appointments/reminders/2027"
PAGES = (
    "",
    *(
        f"/{name}"
        for name in (
            "requests?tag=slow&q=x",
            "activity",
            "settings",
            "requests",
            "queries",
            "exceptions",
        )
    ),
)


def _routes(router: Router) -> None:
    async def home(_request: Request) -> Response:
        for _ in range(6):
            await db.select("SELECT 1 AS ok")
        return text("hello")

    async def boom(_request: Request) -> Response:
        raise RuntimeError("The printer is out of paper")

    router.get("/home", home)
    router.get("/boom", boom)


def _request_at(hours: int, summary: str, status: str, took: float) -> PendingEntry:
    """A request that was recorded some hours ago."""
    return PendingEntry(
        type="request",
        status=status,
        duration_ms=took,
        summary=summary,
        content={"route": summary.partition(" ")[2], "method": summary.partition(" ")[0]},
        occurred_at=now() - timedelta(hours=hours),
        is_error=status == "500",
    )


@pytest.fixture
async def monitor(tmp_path: Path) -> AsyncGenerator[tuple[str, Any]]:
    """The address of a monitor that recorded a day, and a browser page."""
    options = Options(
        env=read_testing_env(
            {"APP_ENV": "local", "DB_URL": f"sqlite+aiosqlite:///{tmp_path / 'monitor.sqlite'}"}
        ),
        routes=Routes(web=_routes),
        packages=(MonitorPackage(),),
        brand=Brand(name="Northstar Veterinary Practice"),
    )
    async with live_server(options) as server:
        await server.app.migrator().run()
        async with server.app.scope():
            old = [
                _request_at(hour, summary, status, took + hour)
                for hour in range(1, 23)
                for summary, status, took in (
                    *[("GET /notes", "200", 24)] * (hour % 7 + 1),
                    (LONG, "200", 812),
                    ("POST /invoices", "500" if hour % 5 == 0 else "303", 404),
                )
            ]
            await record_batch_aggregates(old)
        async with import_playwright_async().async_playwright() as pw:
            browser = await launch_chromium(pw)
            page = await browser.new_page()
            for path in ("home", "boom", "home"):
                await page.request.get(f"{server.url}/{path}")
            yield f"{server.url}/monitor", page
            await browser.close()


async def _fits(page: Any, width: int, height: int) -> None:
    await page.set_viewport_size({"width": width, "height": height})
    assert await page.evaluate("document.documentElement.scrollWidth") <= width


async def test_every_page_fits_every_screen(monitor: tuple[str, Any]) -> None:
    url, page = monitor
    entries = []
    for path in ("/requests", "/queries", "/exceptions"):
        await page.goto(url + path)
        await _fits(page, 320, 640)
        entries.append(await page.locator("td.open a").first.get_attribute("href"))
    for address in (*(url + path for path in PAGES), *(url[:-8] + entry for entry in entries)):
        answer = await page.goto(address)
        assert answer.status == 200, address
        for width, height in SIZES:
            await _fits(page, width, height)
        targets = (".kinds a", ".content button", ".content .button", ".crumb a", ".bar a")
        shown = [one for one in targets if await page.locator(one).count()]
        await assert_mobile_first(page, touch_selectors=tuple(shown))
        assert await page.locator("h1").count() == 1


async def test_the_overview_shows_a_day_as_a_chart(monitor: tuple[str, Any]) -> None:
    url, page = monitor
    await page.goto(url)
    await page.get_by_role("link", name="24 hours").click()
    assert await page.locator(".chart-bar").count() == 60
    assert await page.get_by_text("/vendor/monitor").count() == 0  # not its own files
    assert await page.locator(".chart-bar[height='100.0']").count() >= 1
    assert await page.locator(".chart-error").count() > 0
    await page.locator("td .pill").get_by_text("repeated", exact=True).first.wait_for()
    await page.get_by_text("Answered with an error").wait_for()
    await page.get_by_role("button", name="Pause").click()
    await page.get_by_role("status").get_by_text("Recording is paused.").wait_for()
    await page.get_by_role("button", name="Resume").wait_for()


async def test_a_phone_opens_a_request_with_a_tap_on_its_row(monitor: tuple[str, Any]) -> None:
    url, page = monitor
    await _fits(page, 390, 844)
    await page.goto(url)
    await page.locator(".bar").get_by_role("link", name="Requests").click()
    row = page.locator("tbody tr").filter(has_text="/boom")
    box = await row.bounding_box()
    await page.mouse.click(box["x"] + box["width"] - 20, box["y"] + box["height"] / 2)
    await page.get_by_role("heading", name="GET /boom").wait_for()
    await page.get_by_role("heading", name="Exceptions in this request").wait_for()


async def test_the_page_in_the_admin_panel_fits_every_screen(tmp_path: Path) -> None:
    panel = AdminPackage(pages=monitor_admin_pages(), can_enter=anyone, can_operate=anyone)
    database = f"sqlite+aiosqlite:///{tmp_path / 'admin.sqlite'}"
    options = replace(
        app_options(panel, APP_ENV="local", DB_URL=database),
        packages=(panel, MonitorPackage()),
        routes=Routes(web=_routes),
    )
    async with (
        live_server(options) as server,
        import_playwright_async().async_playwright() as pw,
    ):
        await server.app.migrator().run()
        async with server.app.scope():
            users = server.app.users
            assert users is not None
            await users.create(
                name="Ada",
                email="ada@example.com",
                password=await server.app.hasher.make(PASSWORD),
            )
        page = await (await launch_chromium(pw)).new_page()
        await page.request.get(f"{server.url}/boom")
        await page.goto(f"{server.url}/admin/login")
        await page.fill("#email", "ada@example.com")
        await page.fill("#password", PASSWORD)
        await page.click("button[type=submit]")
        await page.wait_for_url(f"{server.url}/admin")
        await page.goto(f"{server.url}/admin/monitor")
        await page.get_by_text("The printer is out of paper").wait_for()
        for width, height in SIZES:
            await _fits(page, width, height)
        await assert_mobile_first(page, touch_selectors=("main .button", "main td.open a"))
        await page.get_by_role("link", name="Open the monitor").click()
        await page.wait_for_url(f"{server.url}/monitor")
