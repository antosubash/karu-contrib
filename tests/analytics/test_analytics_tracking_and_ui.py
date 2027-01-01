"""End-to-end integration tests for page visits, operations, UI, CLI, and admin integration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from karu import Options, Routes
from karu.auth import LoggedIn, LoginFailed
from karu.routing import Router
from karu.schedule import ScheduledTask, ScheduledTaskFailed, ScheduledTaskFinished
from karu.testing import TestClient
from karu.web import Request, Response, html, json_response
from karu.workflow import RunCompleted, RunFailed

from karu_contrib.admin import AdminPackage
from karu_contrib.analytics import (
    AnalyticsPackage,
    flush,
    operations_summary,
    overview_summary,
    pages_summary,
    track,
)
from karu_contrib.analytics.admin import analytics_admin_pages
from karu_contrib.analytics.testing import (
    assert_operation_tracked,
    assert_page_visited,
    assert_unique_visitors,
)


def _sample_routes(router: Router) -> None:
    async def home(_request: Request) -> Response:
        return html("<h1>Welcome</h1>")

    async def article(request: Request) -> Response:
        slug = request.path_params.get("slug", "")
        return html(f"<h1>Article {slug}</h1>")

    async def inertia_page(_request: Request) -> Response:
        return json_response({"component": "Dashboard", "props": {}}).with_header(
            "X-Inertia", "true"
        )

    async def api_items(_request: Request) -> Response:
        return json_response({"items": [1, 2, 3]})

    async def broken(_request: Request) -> Response:
        return html("<h1>Error</h1>", status=500)

    router.get("/", home).name("home")
    router.get("/articles/{slug}", article).name("articles.show").shareable()
    router.get("/app", inertia_page).name("app.index")
    router.get("/api/items", api_items).name("api.items")
    router.get("/broken", broken).name("broken")


async def test_page_visits_uniques_attribution_and_filtering() -> None:
    async with (
        TestClient(
            Options(
                routes=Routes(web=_sample_routes),
                packages=(AnalyticsPackage(),),
            ),
            env={"APP_ENV": "local"},
        ) as client,
        client.refresh_database(),
    ):
        ua_desktop = (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
        )
        ua_mobile = (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
            "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
        )
        ua_bot = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"

        # Visitor 1 visits /articles/hello twice (even across flushes) -> 2 views, 1 unique
        (
            await client.get(
                "/articles/hello?utm_source=newsletter&utm_medium=email&utm_campaign=launch",
                headers={
                    "User-Agent": ua_desktop,
                    "Referer": "https://news.ycombinator.com/item?id=1",
                    "Accept-Language": "en-US,en;q=0.9",
                },
            )
        ).assert_ok()
        async with client.app.scope():
            await flush()

        (
            await client.get(
                "/articles/hello",
                headers={
                    "User-Agent": ua_desktop,
                    "Referer": "https://news.ycombinator.com/item?id=2",
                    "Accept-Language": "en-US",
                },
            )
        ).assert_ok()

        # Visitor 2 visits /app via Inertia
        (
            await client.get(
                "/app",
                headers={"User-Agent": ua_mobile, "X-Inertia": "true", "Accept-Language": "de-AT"},
            )
        ).assert_ok()

        # Bot visit and JSON API request should NOT count as page visits
        (await client.get("/", headers={"User-Agent": ua_bot})).assert_ok()
        (await client.get("/api/items", headers={"User-Agent": ua_desktop})).assert_ok()

        async with client.app.scope():
            await assert_page_visited("/articles/hello", min_views=2)
            await assert_page_visited("/app", min_views=1)
            await assert_unique_visitors(2)

            p = await pages_summary("24h")
            assert p.page_views == 3
            assert p.unique_visitors == 2
            assert any(r.key == "/articles/{slug}" and r.views == 2 for r in p.top_routes)
            assert any(r.key == "news.ycombinator.com" and r.views == 2 for r in p.referrers)
            assert any(r.key == "newsletter" and r.views == 1 for r in p.utm_sources)
            assert any(r.key == "email" and r.views == 1 for r in p.utm_mediums)
            assert any(r.key == "launch" and r.views == 1 for r in p.utm_campaigns)
            assert {r.key for r in p.devices} == {"Desktop", "Mobile"}
            assert {r.key for r in p.locales} == {"en-us", "de-at"}


async def test_operations_events_and_custom_tracking() -> None:
    @dataclass
    class _FakeUser:
        id: int

        def auth_id(self) -> int:
            return self.id

    async with (
        TestClient(
            Options(
                routes=Routes(web=_sample_routes),
                packages=(AnalyticsPackage(),),
            ),
            env={"APP_ENV": "local"},
        ) as client,
        client.refresh_database(),
    ):
        (await client.get("/api/items")).assert_ok()
        (await client.get("/broken")).assert_status(500)

        async with client.app.scope():
            await track("checkout.completed", value=49.5)
            await track("checkout.failed", value=0.0, is_error=True)

            # Dispatch subsystem events directly to verify listeners
            task = ScheduledTask("command", "reports:daily")
            await client.app.events.dispatch(
                ScheduledTaskFinished(
                    task=task,
                    duration_ms=125.0,
                    started_at=client.app.clock.now(),
                )
            )
            await client.app.events.dispatch(
                ScheduledTaskFailed(
                    task=task,
                    error=RuntimeError("db timeout"),
                    duration_ms=50.0,
                    started_at=client.app.clock.now(),
                )
            )
            await client.app.events.dispatch(RunCompleted("run-1", "orders.fulfill"))
            await client.app.events.dispatch(RunFailed("run-2", "orders.fulfill", "boom"))
            await client.app.events.dispatch(LoggedIn(user=_FakeUser(id=7)))
            await client.app.events.dispatch(LoginFailed(email="x@example.com"))

            await assert_operation_tracked("GET /api/items", category="http")
            await assert_operation_tracked("GET /broken", category="http")
            await assert_operation_tracked("checkout.completed", category="custom")
            await assert_operation_tracked(task.display_name(), category="schedule", min_count=2)
            await assert_operation_tracked("orders.fulfill", category="workflow", min_count=2)
            await assert_operation_tracked("LoggedIn", category="auth")

            ops = await operations_summary("24h")
            assert ops.total_operations >= 9
            assert ops.operation_errors >= 5
            ov = await overview_summary("24h")
            assert ov.active_users == 1


async def test_ui_routes_settings_cli_and_admin_integration() -> None:
    import re

    from admin_app import User, _create_users
    from karu.auth import ModelUsers
    from karu.migrate import Migration

    async with (
        TestClient(
            Options(
                routes=Routes(web=_sample_routes),
                users=ModelUsers(User),
                migrations=(Migration(name="0001_users", up=_create_users),),
                packages=(
                    AnalyticsPackage(),
                    AdminPackage(pages=analytics_admin_pages()),
                ),
            ),
            env={"APP_ENV": "local"},
        ) as client,
        client.refresh_database(),
    ):
        (await client.get("/")).assert_ok()

        # Overview, pages, operations, and settings UI render cleanly with security headers
        res = await client.get("/analytics")
        res.assert_ok()
        res.assert_see_text("Page views over time")
        assert res.headers.get("x-frame-options") == "DENY"
        assert "no-store" in (res.headers.get("cache-control") or "")

        (await client.get("/analytics/pages?window=24h")).assert_ok().assert_see_text(
            "Where visitors come from"
        )
        ops_res = await client.get("/analytics/operations?window=24h&category=http")
        ops_res.assert_ok().assert_see_text("GET /")
        settings_res = await client.get("/analytics/settings")
        settings_res.assert_ok().assert_see_text("Retention (days)")

        # Toggle recording off via POST with CSRF token from form
        match = re.search(r'name="_token"\s+value="([^"]+)"', res.text)
        assert match is not None
        token = match.group(1)
        toggle_res = await client.post("/analytics/settings/recording", data={"_token": token})
        toggle_res.assert_redirect("/analytics")
        (await client.get("/analytics")).assert_ok().assert_see_text("Paused")

        # CLI commands: summary, prune, clear
        summary_cmd = await client.command().run("analytics:summary", "--window=24h")
        assert summary_cmd.exit_code == 0
        assert "Page views:" in summary_cmd.output

        client.travel(timedelta(days=120))
        prune_cmd = await client.command().run("analytics:prune", "--days=90")
        assert prune_cmd.exit_code == 0
        assert "Pruned" in prune_cmd.output

        clear_cmd = await client.command().run("analytics:clear")
        assert clear_cmd.exit_code == 0
        assert "Cleared" in clear_cmd.output

        # Track() respects recording=False and rejects reserved category="total"
        import pytest

        async with client.app.scope():
            assert await track("paused.event") is False
            with pytest.raises(ValueError, match="reserved"):
                await track("bad.op", category="total")


async def test_cross_day_active_users_and_admin_summary_page() -> None:
    from admin_app import PASSWORD, User, _create_users
    from karu import db
    from karu.auth import ModelUsers
    from karu.migrate import Migration

    from karu_contrib.admin import anyone

    async with (
        TestClient(
            Options(
                routes=Routes(web=_sample_routes),
                users=ModelUsers(User),
                migrations=(Migration(name="0001_users", up=_create_users),),
                packages=(
                    AnalyticsPackage(),
                    AdminPackage(
                        can_enter=anyone,
                        can_operate=anyone,
                        pages=analytics_admin_pages(),
                    ),
                ),
            ),
            env={"APP_ENV": "local"},
        ) as client,
        client.refresh_database(),
    ):
        async with client.app.scope():
            pw = await client.app.hasher.make(PASSWORD)
            async with db.session() as sess:
                user = User(name="Ada", email="ada@example.com", password=pw)
                sess.add(user)
            await client.app.events.dispatch(LoggedIn(user=user))
            await flush()

        # Same user logs in on the next day -> 7d WAU must still be 1, not 2
        client.travel(timedelta(days=1))
        async with client.app.scope():
            await client.app.events.dispatch(LoggedIn(user=user))
            await flush()
            ov = await overview_summary("7d")
            assert ov.active_users == 1

        # Authenticated admin can view /admin/analytics summary page
        client.acting_as(user)
        admin_res = await client.get("/admin/analytics")
        admin_res.assert_ok()
        admin_res.assert_see_text("Open the analytics")
