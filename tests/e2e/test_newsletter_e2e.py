"""Mobile-first Playwright E2E tests for Newsletter Studio and public archive pages."""

from __future__ import annotations

import socket
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import pytest
from browser_helpers import assert_mobile_first, import_playwright_async, launch_chromium
from karu import Options, db
from karu.auth import ModelUsers
from karu.config.env import read_testing_env
from karu.testing import live_server
from newsletter_app import USER_MIGRATION, User, sample_lists

from karu_contrib.newsletter import (
    NewsletterPackage,
    anyone,
    create_issue,
    dispatch_issue,
    subscribe,
)

pytestmark = pytest.mark.e2e

SIZES = ((320, 640), (390, 844), (1280, 800))


@pytest.fixture
async def newsletter_site(tmp_path: Path) -> AsyncGenerator[tuple[str, Any]]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    options = Options(
        env=read_testing_env(
            {
                "APP_NAME": "Karu Newsletter",
                "APP_ENV": "local",
                "APP_URL": f"http://127.0.0.1:{port}",
                "SESSION_SECURE_COOKIE": "false",
                "DB_URL": f"sqlite+aiosqlite:///{tmp_path / 'newsletter.sqlite'}",
                "MAIL_MAILER": "memory",
                "QUEUE_DRIVER": "sync",
            }
        ),
        packages=(
            NewsletterPackage(
                can_edit=anyone,
                lists=sample_lists(),
                require_double_opt_in=False,
                subscribe_throttle=None,
            ),
        ),
        users=ModelUsers(User),
        migrations=(USER_MIGRATION,),
    )
    async with live_server(options, port=port) as server:
        await server.app.migrator().run()
        async with server.app.scope():
            hashed = await server.app.hasher.make("secret123456")
            async with db.session() as session:
                session.add(
                    User(name="Editor", email="editor@example.com", password=hashed, is_staff=True)
                )
                await session.flush()
            await subscribe("reader@example.com", "Reader")
            issue = await create_issue(
                subject="Issue #1: Mobile First",
                preview_text="Testing mobile-first layout across viewports.",
                body_markdown=(
                    "## Welcome\n\nThis newsletter renders cleanly on phones and desktops."
                ),
            )
            await dispatch_issue(issue.id)

        async with import_playwright_async().async_playwright() as pw:
            browser = await launch_chromium(pw)
            page = await browser.new_page()
            yield server.url, page
            await browser.close()


@pytest.mark.parametrize(("width", "height"), SIZES)
async def test_public_archive_and_studio_are_mobile_first(
    newsletter_site: tuple[str, Any],
    width: int,
    height: int,
) -> None:
    base_url, page = newsletter_site
    await page.set_viewport_size({"width": width, "height": height})

    # Public archive index & detail
    await page.goto(f"{base_url}/newsletter/", wait_until="networkidle")
    await assert_mobile_first(page)
    await page.goto(f"{base_url}/newsletter/issues/issue-1-mobile-first", wait_until="networkidle")
    await assert_mobile_first(page)

    # Studio login & overview/issues/subscribers/lists
    await page.goto(f"{base_url}/newsletter-studio/login", wait_until="networkidle")
    await assert_mobile_first(page)
    await page.fill('input[name="email"]', "editor@example.com")
    await page.fill('input[name="password"]', "secret123456")
    async with page.expect_navigation(wait_until="networkidle"):
        await page.click('button[type="submit"]')

    for path in (
        "/newsletter-studio/",
        "/newsletter-studio/issues",
        "/newsletter-studio/subscribers",
        "/newsletter-studio/lists",
    ):
        await page.goto(f"{base_url}{path}", wait_until="networkidle")
        await assert_mobile_first(page)
