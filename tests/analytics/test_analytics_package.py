"""Package contract, boot validation, access control, and multi-app isolation tests."""

from __future__ import annotations

import pytest
from karu import App, Options, Routes
from karu.config.env import read_testing_env
from karu.routing import Router
from karu.testing import TestClient
from karu.testing.contracts import contract_package
from karu.web import Request, Response, html

from karu_contrib.analytics import AnalyticsPackage, flush, overview_summary


async def test_package_contract() -> None:
    await contract_package(AnalyticsPackage())


def test_invalid_boot_options_fail_fast() -> None:
    with pytest.raises(Exception, match="flush_interval"):
        App(
            Options(
                env=read_testing_env(),
                packages=(AnalyticsPackage(flush_interval=0),),
            )
        )
    with pytest.raises(Exception, match="max_buffer"):
        App(
            Options(
                env=read_testing_env(),
                packages=(AnalyticsPackage(max_buffer=10),),
            )
        )


async def test_analytics_disabled_via_env_mounts_no_routes() -> None:
    def web_routes(router: Router) -> None:
        async def home(_request: Request) -> Response:
            return html("<h1>Home</h1>")

        router.get("/", home).name("home")

    async with (
        TestClient(
            Options(
                routes=Routes(web=web_routes),
                packages=(AnalyticsPackage(),),
            ),
            env={"APP_ENV": "local", "ANALYTICS_ENABLED": "false"},
        ) as client,
        client.refresh_database(),
    ):
        (await client.get("/")).assert_ok()
        (await client.get("/analytics")).assert_not_found()


async def test_fail_closed_outside_local_when_can_view_is_none() -> None:
    async with (
        TestClient(
            Options(packages=(AnalyticsPackage(),)),
            env={"APP_ENV": "production"},
        ) as client,
        client.refresh_database(),
    ):
        (await client.get("/analytics")).assert_forbidden()


async def test_can_view_requires_authentication_and_authorization() -> None:
    from dataclasses import dataclass

    @dataclass
    class _User:
        id: int
        is_admin: bool

        def auth_id(self) -> int:
            return self.id

    async with (
        TestClient(
            Options(
                packages=(AnalyticsPackage(can_view=lambda user: getattr(user, "is_admin", False)),)
            ),
            env={"APP_ENV": "production"},
        ) as client,
        client.refresh_database(),
    ):
        (await client.get("/analytics")).assert_status(401)
        client.acting_as(_User(id=1, is_admin=False))
        (await client.get("/analytics")).assert_forbidden()
        client.acting_as(_User(id=2, is_admin=True))
        (await client.get("/analytics")).assert_ok()


async def test_two_apps_remain_isolated() -> None:
    def make_options(label: str) -> Options:
        def web_routes(router: Router) -> None:
            async def page(_request: Request) -> Response:
                return html(f"<h1>{label}</h1>")

            router.get(f"/{label}", page).name(label)

        return Options(
            routes=Routes(web=web_routes),
            packages=(AnalyticsPackage(),),
        )

    async with (
        TestClient(make_options("alpha"), env={"APP_ENV": "local"}) as alpha,
        TestClient(make_options("beta"), env={"APP_ENV": "local"}) as beta,
        alpha.refresh_database(),
        beta.refresh_database(),
    ):
        (await alpha.get("/alpha")).assert_ok()
        (await beta.get("/beta")).assert_ok()

        async with alpha.app.scope():
            await flush()
            alpha_sum = await overview_summary("24h")
        async with beta.app.scope():
            await flush()
            beta_sum = await overview_summary("24h")

        assert [r.key for r in alpha_sum.top_pages] == ["/alpha"]
        assert [r.key for r in beta_sum.top_pages] == ["/beta"]
