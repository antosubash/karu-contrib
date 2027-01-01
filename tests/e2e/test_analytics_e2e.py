"""Mobile-first browser E2E tests for ``karu_contrib.analytics``."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import pytest
from browser_helpers import assert_mobile_first, import_playwright_async, launch_chromium
from karu import Options, Routes
from karu.config.env import read_testing_env
from karu.routing import Router
from karu.testing import live_server
from karu.web import Request, Response, html

from karu_contrib.analytics import AnalyticsPackage, flush, track

pytestmark = pytest.mark.e2e


@pytest.fixture
async def analytics_browser(tmp_path: Path) -> AsyncGenerator[tuple[str, Any]]:
    def web_routes(router: Router) -> None:
        async def home(_request: Request) -> Response:
            return html("<h1>Home</h1>")

        router.get("/", home).name("home")

    env = read_testing_env(
        overrides={
            "APP_ENV": "local",
            "DB_URL": f"sqlite+aiosqlite:///{tmp_path / 'analytics.sqlite'}",
        }
    )
    options = Options(
        env=env,
        routes=Routes(web=web_routes),
        packages=(AnalyticsPackage(),),
    )
    async with live_server(options) as server:
        await server.app.migrator().run()
        async with server.app.scope():
            await track("checkout.completed", value=42.0)
            await flush()
        async with import_playwright_async().async_playwright() as pw:
            browser = await launch_chromium(pw)
            page = await browser.new_page()
            await page.goto(f"{server.url}/")
            async with server.app.scope():
                await flush()
            yield f"{server.url}/analytics", page
            await browser.close()


@pytest.mark.parametrize(("width", "height"), [(390, 844), (320, 640)])
async def test_analytics_pages_are_mobile_first(
    analytics_browser: tuple[str, Any], width: int, height: int
) -> None:
    base_url, page = analytics_browser
    for suffix, selectors in (
        ("", (".an-nav a", ".an-btn", ".an-pill")),
        ("/pages", (".an-nav a", ".an-btn", ".an-pill")),
        ("/operations", (".an-nav a", ".an-btn", ".an-pill")),
        ("/settings", (".an-nav a", ".an-btn")),
    ):
        await page.goto(f"{base_url}{suffix}")
        await assert_mobile_first(
            page,
            width=width,
            height=height,
            touch_selectors=selectors,
        )


async def test_analytics_renders_cleanly_on_desktop(
    analytics_browser: tuple[str, Any],
) -> None:
    base_url, page = analytics_browser
    await page.set_viewport_size({"width": 1280, "height": 800})
    await page.goto(base_url)
    assert await page.evaluate("document.documentElement.scrollWidth") <= 1280
    assert await page.locator("h1").inner_text() == "Analytics Overview"
