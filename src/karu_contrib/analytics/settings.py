"""Boot-time configuration and live runtime ``karu.settings`` for ``karu_contrib.analytics``."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from karu import require_app
from karu.auth import Ability
from karu.brand import Brand, ThemeStylesheet
from karu.i18n import gettext_noop as _
from karu.settings import Setting

__all__ = [
    "ANALYTICS_IGNORED_PATHS",
    "ANALYTICS_IGNORE_BOTS",
    "ANALYTICS_RECORDING",
    "ANALYTICS_RETENTION_DAYS",
    "ANALYTICS_TRACK_OPERATIONS",
    "ANALYTICS_TRACK_PAGES",
    "ANALYTICS_TRACK_USERS",
    "DEFAULT_IGNORED_PATHS",
    "AnalyticsConfig",
    "RuntimeSettings",
    "build_runtime_settings",
    "parse_ignored_paths",
    "read_runtime_settings",
]

DEFAULT_IGNORED_PATHS = (
    "/up,/ready,/metrics,/storage,/vendor,/assets,/admin,/monitor,/analytics,"
    "/_karu,/favicon.ico,/robots.txt,/sitemap.xml"
)


def _validate_retention_days(value: int) -> None:
    if value < 1 or value > 3650:
        raise ValueError("Retention days must be between 1 and 3650.")


ANALYTICS_RECORDING: Setting[bool] = Setting(
    key="analytics.recording",
    default=True,
    label=_("Recording enabled"),
    description=_("Master switch for collecting page visits and operational metrics."),
    group="analytics",
)
ANALYTICS_TRACK_PAGES: Setting[bool] = Setting(
    key="analytics.track_pages",
    default=True,
    label=_("Track page visits"),
    description=_("Record page views, cookieless unique visitors, referrers, and devices."),
    group="analytics",
)
ANALYTICS_TRACK_OPERATIONS: Setting[bool] = Setting(
    key="analytics.track_operations",
    default=True,
    label=_("Track operations"),
    description=_("Record HTTP, queue, schedule, workflow, auth, AI, and custom operations."),
    group="analytics",
)
ANALYTICS_IGNORE_BOTS: Setting[bool] = Setting(
    key="analytics.ignore_bots",
    default=True,
    label=_("Filter bots & crawlers"),
    description=_("Ignore common search engine crawlers and automated bot user agents."),
    group="analytics",
)
ANALYTICS_TRACK_USERS: Setting[bool] = Setting(
    key="analytics.track_users",
    default=True,
    label=_("Track active users (DAU/WAU/MAU)"),
    description=_("Count hashed daily active authenticated users without storing raw IDs."),
    group="analytics",
)
ANALYTICS_IGNORED_PATHS: Setting[str] = Setting(
    key="analytics.ignored_paths",
    default=DEFAULT_IGNORED_PATHS,
    label=_("Ignored path prefixes"),
    description=_("Comma-separated URL prefixes excluded from page-visit tracking."),
    group="analytics",
)
ANALYTICS_RETENTION_DAYS: Setting[int] = Setting(
    key="analytics.retention_days",
    default=90,
    label=_("Retention (days)"),
    description=_("Number of days to keep rollup buckets and daily unique sets."),
    group="analytics",
    validator=_validate_retention_days,
)


@lru_cache(maxsize=64)
def parse_ignored_paths(raw: str) -> tuple[str, ...]:
    """Split a comma-separated list of ignored URL path prefixes."""
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def build_runtime_settings() -> tuple[Setting[Any], ...]:
    """Return all live-editable ``karu.settings`` definitions for ``karu_contrib.analytics``."""
    return (
        ANALYTICS_RECORDING,
        ANALYTICS_TRACK_PAGES,
        ANALYTICS_TRACK_OPERATIONS,
        ANALYTICS_IGNORE_BOTS,
        ANALYTICS_TRACK_USERS,
        ANALYTICS_IGNORED_PATHS,
        ANALYTICS_RETENTION_DAYS,
    )


@dataclass(frozen=True, slots=True)
class RuntimeSettings:
    """Snapshot of live ``analytics.*`` runtime settings read in a single settings lookup."""

    recording: bool = True
    track_pages: bool = True
    track_operations: bool = True
    ignore_bots: bool = True
    track_users: bool = True
    ignored_paths: tuple[str, ...] = parse_ignored_paths(DEFAULT_IGNORED_PATHS)


_DEFAULT_RUNTIME = RuntimeSettings()


async def read_runtime_settings() -> RuntimeSettings:
    """Read all ``analytics.*`` runtime settings via one cached ``settings.all()`` lookup."""
    try:
        values = await require_app("karu_analytics").settings.all()
    except Exception:
        return _DEFAULT_RUNTIME
    if not values:
        return _DEFAULT_RUNTIME
    raw_ignored = values.get(ANALYTICS_IGNORED_PATHS.key)
    ignored = (
        parse_ignored_paths(str(raw_ignored))
        if raw_ignored is not None
        else _DEFAULT_RUNTIME.ignored_paths
    )
    return RuntimeSettings(
        recording=bool(values.get(ANALYTICS_RECORDING.key, True)),
        track_pages=bool(values.get(ANALYTICS_TRACK_PAGES.key, True)),
        track_operations=bool(values.get(ANALYTICS_TRACK_OPERATIONS.key, True)),
        ignore_bots=bool(values.get(ANALYTICS_IGNORE_BOTS.key, True)),
        track_users=bool(values.get(ANALYTICS_TRACK_USERS.key, True)),
        ignored_paths=ignored,
    )


@dataclass(frozen=True, slots=True)
class AnalyticsConfig:
    """Boot-time per-App configuration for ``karu_contrib.analytics``."""

    enabled: bool
    path: str
    can_view: Ability[Any] | None
    can_manage: Ability[Any] | None
    brand: Brand | None
    stylesheet: ThemeStylesheet | None
    is_local: bool
    flush_interval: float
    max_buffer: int
    runtime_keys: tuple[str, ...]
