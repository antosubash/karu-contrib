"""Routes and middleware stack for ``karu_contrib.analytics``."""

from __future__ import annotations

from collections.abc import Callable

from karu.auth import via
from karu.brand import ThemeStylesheet
from karu.middleware import CacheHeaders, PreventStaleDatabaseReads, SecurityHeaders
from karu.routing import Router
from karu.session import EncryptCookies, StartSession, ValidateCSRFToken
from karu.web import Request, Response

from karu_contrib.analytics.handlers import operations, overview, pages, settings
from karu_contrib.analytics.middleware import (
    ApplyAnalyticsBrand,
    RequireAnalyticsManage,
    RequireAnalyticsView,
    signed_in_user,
)

__all__ = ["routes_at"]

_CONTENT_POLICY = (
    "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)


def routes_at(
    path: str,
    session: StartSession,
    *,
    stylesheet: ThemeStylesheet | None = None,
) -> Callable[[Router], None]:
    """Return a registrar callback mounting the analytics UI under ``path``."""

    def register(router: Router) -> None:
        before = len(router.routes)
        if stylesheet is not None:

            async def _serve_analytics_theme(request: Request) -> Response:
                request.same_for_everyone()
                return stylesheet.serve_response(version=request.query_params.get("v", ""))

            router.get(stylesheet.path, _serve_analytics_theme).name("analytics.theme")

        panel = router.prefix(path).name("analytics.")
        base = panel.middleware(
            SecurityHeaders(frame_options="DENY", content_security_policy=_CONTENT_POLICY),
            CacheHeaders(cache_control="no-store"),
            ApplyAnalyticsBrand(),
            EncryptCookies(),
            session,
            via(signed_in_user).optional(),
            ValidateCSRFToken(),
            PreventStaleDatabaseReads(),
            RequireAnalyticsView(),
        )
        base.group(_analytics_routes)
        for route in router.routes[before:]:
            route.openapi(include_in_schema=False)

    return register


def _analytics_routes(router: Router) -> None:
    router.get("/", overview.index).name("overview")
    router.get("/pages", pages.index).name("pages.index")
    router.get("/operations", operations.index).name("operations.index")
    router.get("/settings", settings.index).name("settings.index")
    router.middleware(RequireAnalyticsManage()).group(_manage_routes)


def _manage_routes(router: Router) -> None:
    router.post("/settings/recording", settings.toggle_recording).name("settings.toggle_recording")
    router.post("/settings/clear", settings.clear_data).name("settings.clear")
    router.post("/settings/{key}", settings.update).name("settings.update")
    router.post("/settings/{key}/reset", settings.destroy).name("settings.destroy")
