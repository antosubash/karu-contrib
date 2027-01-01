"""HTTP page-visit middleware and operational lifecycle event collectors."""

from __future__ import annotations

import contextlib
import time
from collections.abc import Awaitable, Callable
from datetime import UTC
from typing import Any

from karu import dates, services_of
from karu.auth import (
    LoggedIn,
    LoggedOut,
    LoginFailed,
    LoginThrottled,
    PasswordReset,
    TwoFactorFailed,
    TwoFactorThrottled,
    Verified,
)
from karu.auth import user as current_user
from karu.queue import JobFailed, JobProcessed
from karu.schedule import ScheduledTaskFailed, ScheduledTaskFinished, ScheduledTaskSkipped
from karu.web import Request, Response
from karu.workflow import RunCancelled, RunCompleted, RunFailed

from karu_contrib.analytics.buffer import (
    AnalyticsBuffer,
    OperationEvent,
    PageVisitEvent,
    is_paused,
    recording_paused,
)
from karu_contrib.analytics.privacy import (
    extract_primary_locale,
    extract_referrer_host,
    parse_user_agent,
    sanitize_text,
    user_hash,
    visitor_hash,
)
from karu_contrib.analytics.settings import AnalyticsConfig, read_runtime_settings

__all__ = [
    "AUTH_EVENTS",
    "AnalyticsMiddleware",
    "on_ai_usage",
    "on_auth_event",
    "on_job_failed",
    "on_job_processed",
    "on_run_cancelled",
    "on_run_completed",
    "on_run_failed",
    "on_task_failed",
    "on_task_finished",
    "on_task_skipped",
]

AUTH_EVENTS: tuple[type[Any], ...] = (
    LoggedIn,
    LoginFailed,
    LoginThrottled,
    LoggedOut,
    PasswordReset,
    Verified,
    TwoFactorFailed,
    TwoFactorThrottled,
)

_AUTH_ERROR_EVENTS = (LoginFailed, LoginThrottled, TwoFactorFailed, TwoFactorThrottled)


def _matches_prefix(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(path == prefix or path.startswith(prefix.rstrip("/") + "/") for prefix in prefixes)


def _is_page_response(response: Response, *, is_inertia: bool) -> bool:
    if is_inertia or response.headers.get("x-inertia", "").lower() == "true":
        return True
    ctype = (response.headers.get("content-type") or response.media_type or "").lower()
    return "text/html" in ctype


def _current_user_digest() -> str:
    cur = current_user()
    if cur is None:
        return ""
    auth_id = getattr(cur, "auth_id", None)
    raw = str(auth_id()) if callable(auth_id) else str(getattr(cur, "id", ""))
    return user_hash(raw) if raw else ""


class AnalyticsMiddleware:
    """Global middleware capturing page visits and HTTP operational metrics."""

    async def handle(
        self,
        request: Request,
        next_handler: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if is_paused():
            return await next_handler(request)

        # Snapshot visitor headers before routing/shareable() can strip Referer or cookies.
        method = request.method
        path = request.path
        host = request.hostname
        ip_net = request.ip_network
        ua = request.headers.get("user-agent", "")
        referer = request.headers.get("referer", "")
        accept_lang = request.headers.get("accept-language", "")
        is_inertia = request.is_inertia
        qp = request.query_params
        utm_source = sanitize_text(qp.get("utm_source", ""), max_bytes=120)
        utm_medium = sanitize_text(qp.get("utm_medium", ""), max_bytes=120)
        utm_campaign = sanitize_text(qp.get("utm_campaign", ""), max_bytes=120)

        started = time.perf_counter()
        status = 500
        response: Response | None = None
        try:
            response = await next_handler(request)
            status = response.status
            return response
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            with contextlib.suppress(Exception):
                await self._record(
                    request=request,
                    response=response,
                    status=status,
                    method=method,
                    path=path,
                    host=host,
                    ip_net=ip_net,
                    ua=ua,
                    referer=referer,
                    accept_lang=accept_lang,
                    is_inertia=is_inertia,
                    utm_source=utm_source,
                    utm_medium=utm_medium,
                    utm_campaign=utm_campaign,
                    duration_ms=duration_ms,
                )

    async def _record(
        self,
        *,
        request: Request,
        response: Response | None,
        status: int,
        method: str,
        path: str,
        host: str,
        ip_net: str,
        ua: str,
        referer: str,
        accept_lang: str,
        is_inertia: bool,
        utm_source: str,
        utm_medium: str,
        utm_campaign: str,
        duration_ms: float,
    ) -> None:
        try:
            cfg = services_of(AnalyticsConfig)
            buf = services_of(AnalyticsBuffer)
        except LookupError:
            return
        if not cfg.enabled:
            return
        if cfg.path and (path == cfg.path or path.startswith(cfg.path + "/")):
            return
        with recording_paused():
            rt = await read_runtime_settings()
        if not rt.recording:
            return

        now_dt = dates.now()
        day = now_dt.astimezone(UTC).strftime("%Y-%m-%d")
        u_hash = _current_user_digest() if rt.track_users else ""
        route = request.route_pattern or path

        if rt.track_operations:
            buf.enqueue_operation(
                OperationEvent(
                    occurred_at=now_dt,
                    category="http",
                    name=f"{method} {route}",
                    is_error=status >= 500,
                    value=duration_ms,
                    user_hash=u_hash,
                )
            )

        if method != "GET" or response is None or not (200 <= status < 400):
            return
        if not rt.track_pages:
            return
        if not _is_page_response(response, is_inertia=is_inertia):
            return
        if _matches_prefix(path, rt.ignored_paths):
            return

        device, browser, os_name, is_bot = parse_user_agent(ua)
        if is_bot and rt.ignore_bots:
            return

        v_hash = visitor_hash(day, ip_net, ua, host)
        ref_host = extract_referrer_host(referer, own_host=host)
        locale = extract_primary_locale(accept_lang)

        buf.enqueue_page(
            PageVisitEvent(
                occurred_at=now_dt,
                path=sanitize_text(path, max_bytes=500) or "/",
                route=sanitize_text(route, max_bytes=500),
                visitor_hash=v_hash,
                duration_ms=duration_ms,
                referrer=ref_host,
                utm_source=utm_source,
                utm_medium=utm_medium,
                utm_campaign=utm_campaign,
                device=device,
                browser=browser,
                os_name=os_name,
                locale=locale,
                user_hash=u_hash,
            )
        )


async def _record_op(
    category: str,
    name: str,
    *,
    is_error: bool = False,
    value: float = 0.0,
    user_digest: str = "",
) -> None:
    if is_paused():
        return
    try:
        cfg = services_of(AnalyticsConfig)
        buf = services_of(AnalyticsBuffer)
    except LookupError:
        return
    if not cfg.enabled:
        return
    with recording_paused():
        rt = await read_runtime_settings()
    if not rt.recording or not rt.track_operations:
        return
    buf.enqueue_operation(
        OperationEvent(
            occurred_at=dates.now(),
            category=category,
            name=sanitize_text(name, max_bytes=500),
            is_error=is_error,
            value=max(0.0, float(value)),
            user_hash=user_digest,
        )
    )


async def on_job_processed(event: JobProcessed) -> None:
    duration = float(getattr(event, "duration_ms", None) or 0.0)
    await _record_op(
        "job",
        event.envelope.job_name,
        is_error=event.err is not None,
        value=duration,
    )


async def on_job_failed(event: JobFailed) -> None:
    duration = float(getattr(event, "duration_ms", None) or 0.0)
    await _record_op(
        "job",
        f"{event.envelope.job_name} (failed)",
        is_error=True,
        value=duration,
    )


async def on_task_finished(event: ScheduledTaskFinished) -> None:
    await _record_op("schedule", event.task.display_name(), is_error=False, value=event.duration_ms)


async def on_task_failed(event: ScheduledTaskFailed) -> None:
    await _record_op("schedule", event.task.display_name(), is_error=True, value=event.duration_ms)


async def on_task_skipped(event: ScheduledTaskSkipped) -> None:
    await _record_op(
        "schedule", f"{event.task.display_name()} (skipped)", is_error=False, value=0.0
    )


async def on_run_completed(event: RunCompleted) -> None:
    duration = float(getattr(event, "duration_ms", None) or 0.0)
    await _record_op("workflow", event.workflow_name, is_error=False, value=duration)


async def on_run_failed(event: RunFailed) -> None:
    duration = float(getattr(event, "duration_ms", None) or 0.0)
    await _record_op("workflow", event.workflow_name, is_error=True, value=duration)


async def on_run_cancelled(event: RunCancelled) -> None:
    duration = float(getattr(event, "duration_ms", None) or 0.0)
    await _record_op(
        "workflow",
        f"{event.workflow_name} (cancelled)",
        is_error=False,
        value=duration,
    )


async def on_auth_event(event: Any) -> None:
    if is_paused():
        return
    try:
        cfg = services_of(AnalyticsConfig)
        buf = services_of(AnalyticsBuffer)
    except LookupError:
        return
    if not cfg.enabled:
        return
    with recording_paused():
        rt = await read_runtime_settings()
    if not rt.recording or not rt.track_operations:
        return
    u_digest = ""
    if isinstance(event, LoggedIn) and event.user is not None and rt.track_users:
        auth_id = getattr(event.user, "auth_id", None)
        raw = str(auth_id()) if callable(auth_id) else str(getattr(event.user, "id", ""))
        if raw:
            u_digest = user_hash(raw)
    buf.enqueue_operation(
        OperationEvent(
            occurred_at=dates.now(),
            category="auth",
            name=sanitize_text(type(event).__name__, max_bytes=500),
            is_error=isinstance(event, _AUTH_ERROR_EVENTS),
            value=0.0,
            user_hash=u_digest,
        )
    )


async def on_ai_usage(event: Any) -> None:
    agent = getattr(event, "agent", "agent")
    model = getattr(event, "model", "model")
    tokens = float(getattr(event, "total_tokens", 0) or 0)
    await _record_op("ai", f"{agent} ({model})", is_error=False, value=tokens)
