"""Self-hosted page-visit and operational analytics for Karu applications."""

from __future__ import annotations

from karu_contrib.analytics.buffer import flush, recording_paused, track
from karu_contrib.analytics.package import AnalyticsPackage
from karu_contrib.analytics.rules import Rule, anyone, no_one
from karu_contrib.analytics.settings import (
    ANALYTICS_IGNORE_BOTS,
    ANALYTICS_IGNORED_PATHS,
    ANALYTICS_RECORDING,
    ANALYTICS_RETENTION_DAYS,
    ANALYTICS_TRACK_OPERATIONS,
    ANALYTICS_TRACK_PAGES,
    ANALYTICS_TRACK_USERS,
    AnalyticsConfig,
)
from karu_contrib.analytics.store import (
    WINDOWS,
    CategorySummary,
    DimensionRow,
    OperationRow,
    OperationsSummary,
    OverviewSummary,
    PagesSummary,
    TrendPoint,
    clear_all,
    operations_summary,
    overview_summary,
    pages_summary,
    prune_before,
)

__all__ = [
    "ANALYTICS_IGNORED_PATHS",
    "ANALYTICS_IGNORE_BOTS",
    "ANALYTICS_RECORDING",
    "ANALYTICS_RETENTION_DAYS",
    "ANALYTICS_TRACK_OPERATIONS",
    "ANALYTICS_TRACK_PAGES",
    "ANALYTICS_TRACK_USERS",
    "WINDOWS",
    "AnalyticsConfig",
    "AnalyticsPackage",
    "CategorySummary",
    "DimensionRow",
    "OperationRow",
    "OperationsSummary",
    "OverviewSummary",
    "PagesSummary",
    "Rule",
    "TrendPoint",
    "anyone",
    "clear_all",
    "flush",
    "no_one",
    "operations_summary",
    "overview_summary",
    "pages_summary",
    "prune_before",
    "recording_paused",
    "track",
]
