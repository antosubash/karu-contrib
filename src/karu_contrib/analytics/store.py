"""Multi-resolution rollup storage, query summaries, and retention pruning for analytics."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from karu import db
from karu.dates import now
from sqlalchemy import delete, desc, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from karu_contrib.analytics.buffer import OperationEvent, PageVisitEvent, recording_paused
from karu_contrib.analytics.models import (
    AnalyticsDailyUnique,
    AnalyticsOperationBucket,
    AnalyticsPageBucket,
)
from karu_contrib.analytics.privacy import key_hash_of, sanitize_text

__all__ = [
    "WINDOWS",
    "CategorySummary",
    "DimensionRow",
    "OperationRow",
    "OperationsSummary",
    "OverviewSummary",
    "PagesSummary",
    "TrendPoint",
    "clear_all",
    "operations_summary",
    "overview_summary",
    "pages_summary",
    "prune_before",
    "record_batch",
]

# window_name -> (span_seconds, bucket_period_seconds)
WINDOWS: dict[str, tuple[int, int]] = {
    "24h": (86400, 3600),
    "7d": (604800, 86400),
    "30d": (2592000, 86400),
    "90d": (7776000, 86400),
}
_PERIODS: tuple[int, ...] = (3600, 86400)
_TOTAL_KEY = "_all_"
_MAX_KEY_BYTES = 500


@dataclass(frozen=True, slots=True)
class TrendPoint:
    """One time bucket for inline SVG trend charts."""

    bucket: int
    label: str
    primary: int
    secondary: int
    primary_pct: int
    secondary_pct: int


@dataclass(frozen=True, slots=True)
class DimensionRow:
    """Aggregated page-visit breakdown row (top page, referrer, UTM, device, browser, etc.)."""

    key: str
    views: int
    uniques: int
    avg_ms: float
    share_pct: float


@dataclass(frozen=True, slots=True)
class OperationRow:
    """Aggregated operation row (route, job, schedule task, workflow, auth, AI, custom)."""

    category: str
    key: str
    count: int
    error_count: int
    error_rate_pct: float
    avg_value: float
    max_value: float


@dataclass(frozen=True, slots=True)
class CategorySummary:
    """High-level totals for a single operation category."""

    category: str
    count: int
    error_count: int
    error_rate_pct: float
    avg_value: float


@dataclass(frozen=True, slots=True)
class OverviewSummary:
    """Combined executive summary for ``/analytics``."""

    window: str
    page_views: int
    unique_visitors: int
    active_users: int
    avg_page_ms: float
    total_operations: int
    operation_errors: int
    operation_error_rate_pct: float
    page_series: list[TrendPoint]
    operation_series: list[TrendPoint]
    top_pages: list[DimensionRow]
    top_referrers: list[DimensionRow]
    category_totals: list[CategorySummary]


@dataclass(frozen=True, slots=True)
class PagesSummary:
    """Detailed page-visit and attribution summary for ``/analytics/pages``."""

    window: str
    page_views: int
    unique_visitors: int
    avg_page_ms: float
    series: list[TrendPoint]
    top_pages: list[DimensionRow]
    top_routes: list[DimensionRow]
    referrers: list[DimensionRow]
    utm_sources: list[DimensionRow]
    utm_mediums: list[DimensionRow]
    utm_campaigns: list[DimensionRow]
    devices: list[DimensionRow]
    browsers: list[DimensionRow]
    operating_systems: list[DimensionRow]
    locales: list[DimensionRow]


@dataclass(frozen=True, slots=True)
class OperationsSummary:
    """Detailed operational analytics summary for ``/analytics/operations``."""

    window: str
    active_category: str
    total_operations: int
    operation_errors: int
    operation_error_rate_pct: float
    series: list[TrendPoint]
    categories: list[CategorySummary]
    rows: list[OperationRow]


_INSERT_CHUNK_SIZE = 250


def _align_bucket(epoch_s: int, period: int) -> int:
    return (epoch_s // period) * period


def _dialect_name(sess: AsyncSession) -> str:
    bind = sess.get_bind()
    return bind.dialect.name if bind is not None else "sqlite"


def _dialect_insert(sess: AsyncSession, model: Any) -> Any:
    return pg_insert(model) if _dialect_name(sess) == "postgresql" else sqlite_insert(model)


def _max_expr(sess: AsyncSession, left: Any, right: Any) -> Any:
    if _dialect_name(sess) == "postgresql":
        return func.greatest(left, right)
    return func.max(left, right)


async def _claim_daily_uniques(
    sess: AsyncSession,
    candidates: set[tuple[str, str, str]],
) -> set[tuple[str, str, str]]:
    """Insert candidate ``(day, scope, hash)`` rows in chunks and return newly inserted ones."""
    if not candidates:
        return set()
    rows = [
        {"day": day, "scope": scope, "hash": digest} for day, scope, digest in sorted(candidates)
    ]
    claimed: set[tuple[str, str, str]] = set()
    for idx in range(0, len(rows), _INSERT_CHUNK_SIZE):
        chunk = rows[idx : idx + _INSERT_CHUNK_SIZE]
        ins = _dialect_insert(sess, AnalyticsDailyUnique)
        stmt = (
            ins.values(chunk)
            .on_conflict_do_nothing(index_elements=["day", "scope", "hash"])
            .returning(
                AnalyticsDailyUnique.day,
                AnalyticsDailyUnique.scope,
                AnalyticsDailyUnique.hash,
            )
        )
        result = await sess.execute(stmt)
        claimed.update((str(r[0]), str(r[1]), str(r[2])) for r in result.all())
    return claimed


async def record_batch(
    pages: Sequence[PageVisitEvent],
    operations: Sequence[OperationEvent],
    *,
    session: AsyncSession | None = None,
) -> None:
    """Fold page visits and operations into hourly/daily buckets and upsert atomically."""
    if not pages and not operations:
        return

    unique_candidates: set[tuple[str, str, str]] = set()
    for p in pages:
        day = p.occurred_at.astimezone(UTC).strftime("%Y-%m-%d")
        if p.visitor_hash:
            unique_candidates.add((day, "visitor", p.visitor_hash))
            unique_candidates.add((day, "page", key_hash_of(p.path, p.visitor_hash)))
        if p.user_hash:
            unique_candidates.add((day, "user", p.user_hash))
    for op in operations:
        if op.user_hash:
            day = op.occurred_at.astimezone(UTC).strftime("%Y-%m-%d")
            unique_candidates.add((day, "user", op.user_hash))

    async def _write(sess: AsyncSession) -> None:
        newly_seen = await _claim_daily_uniques(sess, unique_candidates)
        page_rows = _fold_pages(pages, newly_seen)
        op_rows = _fold_operations(operations)

        for idx in range(0, len(page_rows), _INSERT_CHUNK_SIZE):
            chunk = page_rows[idx : idx + _INSERT_CHUNK_SIZE]
            ins = _dialect_insert(sess, AnalyticsPageBucket)
            stmt = ins.values(chunk).on_conflict_do_update(
                index_elements=["bucket", "period", "dimension", "key_hash"],
                set_={
                    "views": AnalyticsPageBucket.views + ins.excluded.views,
                    "uniques": AnalyticsPageBucket.uniques + ins.excluded.uniques,
                    "sum_ms": AnalyticsPageBucket.sum_ms + ins.excluded.sum_ms,
                    "max_ms": _max_expr(sess, AnalyticsPageBucket.max_ms, ins.excluded.max_ms),
                },
            )
            await sess.execute(stmt)

        for idx in range(0, len(op_rows), _INSERT_CHUNK_SIZE):
            chunk = op_rows[idx : idx + _INSERT_CHUNK_SIZE]
            ins = _dialect_insert(sess, AnalyticsOperationBucket)
            stmt = ins.values(chunk).on_conflict_do_update(
                index_elements=["bucket", "period", "category", "key_hash"],
                set_={
                    "count": AnalyticsOperationBucket.count + ins.excluded.count,
                    "error_count": AnalyticsOperationBucket.error_count + ins.excluded.error_count,
                    "sum_value": AnalyticsOperationBucket.sum_value + ins.excluded.sum_value,
                    "max_value": _max_expr(
                        sess, AnalyticsOperationBucket.max_value, ins.excluded.max_value
                    ),
                },
            )
            await sess.execute(stmt)

    if session is not None:
        await _write(session)
        return
    async with db.session() as sess:
        await _write(sess)


def _fold_pages(
    pages: Sequence[PageVisitEvent],
    newly_seen: set[tuple[str, str, str]],
) -> list[dict[str, Any]]:
    if not pages:
        return []
    acc: dict[tuple[int, int, str, str], list[Any]] = {}
    counted_visitors: set[tuple[str, str]] = set()
    counted_page_visitors: set[tuple[str, str, str]] = set()

    def _add(ts: int, dim: str, key: str, ms: float, is_unique: bool) -> None:
        cleaned = sanitize_text(key, max_bytes=_MAX_KEY_BYTES)
        if not cleaned:
            return
        khash = key_hash_of("page", dim, cleaned)
        u_inc = 1 if is_unique else 0
        for period in _PERIODS:
            bucket = _align_bucket(ts, period)
            slot_key = (bucket, period, dim, khash)
            slot = acc.get(slot_key)
            if slot is None:
                acc[slot_key] = [cleaned, 1, u_inc, ms, ms]
            else:
                slot[1] += 1
                slot[2] += u_inc
                slot[3] += ms
                if ms > slot[4]:
                    slot[4] = ms

    for p in pages:
        ts = int(p.occurred_at.timestamp())
        day = p.occurred_at.astimezone(UTC).strftime("%Y-%m-%d")
        ms = max(0.0, float(p.duration_ms))

        is_new_visitor = False
        if p.visitor_hash and (day, "visitor", p.visitor_hash) in newly_seen:
            vk = (day, p.visitor_hash)
            if vk not in counted_visitors:
                counted_visitors.add(vk)
                is_new_visitor = True

        is_new_page_visitor = False
        if p.visitor_hash:
            page_digest = key_hash_of(p.path, p.visitor_hash)
            if (day, "page", page_digest) in newly_seen:
                pk = (day, p.path, p.visitor_hash)
                if pk not in counted_page_visitors:
                    counted_page_visitors.add(pk)
                    is_new_page_visitor = True

        _add(ts, "total", _TOTAL_KEY, ms, is_new_visitor)
        _add(ts, "page", p.path or "/", ms, is_new_page_visitor)
        if p.route:
            _add(ts, "route", p.route, ms, is_new_visitor)
        if p.referrer:
            _add(ts, "referrer", p.referrer, ms, is_new_visitor)
        if p.utm_source:
            _add(ts, "utm_source", p.utm_source, ms, is_new_visitor)
        if p.utm_medium:
            _add(ts, "utm_medium", p.utm_medium, ms, is_new_visitor)
        if p.utm_campaign:
            _add(ts, "utm_campaign", p.utm_campaign, ms, is_new_visitor)
        _add(ts, "device", p.device or "Desktop", ms, is_new_visitor)
        _add(ts, "browser", p.browser or "Other", ms, is_new_visitor)
        _add(ts, "os", p.os_name or "Other", ms, is_new_visitor)
        if p.locale:
            _add(ts, "locale", p.locale, ms, is_new_visitor)

    return [
        {
            "bucket": bucket,
            "period": period,
            "dimension": dim,
            "key_hash": khash,
            "key": val[0],
            "views": val[1],
            "uniques": val[2],
            "sum_ms": val[3],
            "max_ms": val[4],
        }
        for (bucket, period, dim, khash), val in sorted(acc.items())
    ]


def _fold_operations(operations: Sequence[OperationEvent]) -> list[dict[str, Any]]:
    if not operations:
        return []
    acc: dict[tuple[int, int, str, str], list[Any]] = {}

    def _add(ts: int, category: str, key: str, value: float, is_error: bool) -> None:
        cleaned = sanitize_text(key, max_bytes=_MAX_KEY_BYTES)
        if not cleaned:
            return
        khash = key_hash_of("op", category, cleaned)
        err_inc = 1 if is_error else 0
        for period in _PERIODS:
            bucket = _align_bucket(ts, period)
            slot_key = (bucket, period, category, khash)
            slot = acc.get(slot_key)
            if slot is None:
                acc[slot_key] = [cleaned, 1, err_inc, value, value]
            else:
                slot[1] += 1
                slot[2] += err_inc
                slot[3] += value
                if value > slot[4]:
                    slot[4] = value

    for op in operations:
        ts = int(op.occurred_at.timestamp())
        val = max(0.0, float(op.value))
        cat = sanitize_text(op.category, max_bytes=32).lower() or "custom"
        if cat == "total":
            cat = "custom"
        _add(ts, "total", _TOTAL_KEY, val, op.is_error)
        _add(ts, cat, op.name, val, op.is_error)

    return [
        {
            "bucket": bucket,
            "period": period,
            "category": cat,
            "key_hash": khash,
            "key": val[0],
            "count": val[1],
            "error_count": val[2],
            "sum_value": val[3],
            "max_value": val[4],
        }
        for (bucket, period, cat, khash), val in sorted(acc.items())
    ]


def _window_bounds(window: str) -> tuple[str, int, int, int]:
    key = window if window in WINDOWS else "7d"
    span, period = WINDOWS[key]
    current_ts = int(now().timestamp())
    end_bucket = _align_bucket(current_ts, period)
    start_bucket = end_bucket - span + period
    return key, period, start_bucket, end_bucket


def _bucket_label(bucket: int, period: int) -> str:
    dt = datetime.fromtimestamp(bucket, tz=UTC)
    return dt.strftime("%H:%M") if period < 86400 else dt.strftime("%b %d")


def _build_series(
    start_bucket: int,
    end_bucket: int,
    period: int,
    by_bucket: dict[int, tuple[int, int]],
) -> list[TrendPoint]:
    buckets = list(range(start_bucket, end_bucket + 1, period))
    max_val = max((by_bucket.get(b, (0, 0))[0] for b in buckets), default=0)
    points: list[TrendPoint] = []
    for b in buckets:
        primary, secondary = by_bucket.get(b, (0, 0))
        p_pct = round((primary / max_val) * 100) if max_val > 0 else 0
        s_pct = round((secondary / max_val) * 100) if max_val > 0 else 0
        points.append(
            TrendPoint(
                bucket=b,
                label=_bucket_label(b, period),
                primary=primary,
                secondary=secondary,
                primary_pct=p_pct,
                secondary_pct=s_pct,
            )
        )
    return points


async def _top_dimension(
    sess: AsyncSession,
    *,
    period: int,
    start_bucket: int,
    dimension: str,
    total_views: int,
    limit: int = 10,
) -> list[DimensionRow]:
    stmt = (
        select(
            AnalyticsPageBucket.key,
            func.sum(AnalyticsPageBucket.views).label("views"),
            func.sum(AnalyticsPageBucket.uniques).label("uniques"),
            func.sum(AnalyticsPageBucket.sum_ms).label("sum_ms"),
        )
        .where(
            AnalyticsPageBucket.period == period,
            AnalyticsPageBucket.dimension == dimension,
            AnalyticsPageBucket.bucket >= start_bucket,
        )
        .group_by(AnalyticsPageBucket.key)
        .order_by(desc("views"))
        .limit(limit)
    )
    rows = (await sess.execute(stmt)).all()
    out: list[DimensionRow] = []
    for key, views, uniques, sum_ms in rows:
        v = int(views or 0)
        u = int(uniques or 0)
        avg = round(float(sum_ms or 0.0) / v, 1) if v > 0 else 0.0
        share = round((v / total_views) * 100.0, 1) if total_views > 0 else 0.0
        out.append(DimensionRow(key=str(key), views=v, uniques=u, avg_ms=avg, share_pct=share))
    return out


async def _category_totals(
    sess: AsyncSession,
    *,
    period: int,
    start_bucket: int,
) -> list[CategorySummary]:
    stmt = (
        select(
            AnalyticsOperationBucket.category,
            func.sum(AnalyticsOperationBucket.count).label("cnt"),
            func.sum(AnalyticsOperationBucket.error_count).label("errs"),
            func.sum(AnalyticsOperationBucket.sum_value).label("sum_val"),
        )
        .where(
            AnalyticsOperationBucket.period == period,
            AnalyticsOperationBucket.category != "total",
            AnalyticsOperationBucket.bucket >= start_bucket,
        )
        .group_by(AnalyticsOperationBucket.category)
        .order_by(desc("cnt"))
    )
    rows = (await sess.execute(stmt)).all()
    out: list[CategorySummary] = []
    for cat, cnt, errs, sum_val in rows:
        c = int(cnt or 0)
        e = int(errs or 0)
        err_pct = round((e / c) * 100.0, 1) if c > 0 else 0.0
        avg = round(float(sum_val or 0.0) / c, 1) if c > 0 else 0.0
        out.append(
            CategorySummary(
                category=str(cat),
                count=c,
                error_count=e,
                error_rate_pct=err_pct,
                avg_value=avg,
            )
        )
    return out


async def _count_active_users(sess: AsyncSession, start_bucket: int) -> int:
    start_day = datetime.fromtimestamp(start_bucket, tz=UTC).strftime("%Y-%m-%d")
    stmt = select(func.count(func.distinct(AnalyticsDailyUnique.hash))).where(
        AnalyticsDailyUnique.scope == "user",
        AnalyticsDailyUnique.day >= start_day,
    )
    return int((await sess.scalar(stmt)) or 0)


async def overview_summary(window: str = "7d") -> OverviewSummary:
    """Return combined page-visit and operations analytics for ``window``."""
    key, period, start_bucket, end_bucket = _window_bounds(window)
    with recording_paused():
        async with db.session(read_only=True) as sess:
            page_rows = (
                await sess.execute(
                    select(
                        AnalyticsPageBucket.bucket,
                        AnalyticsPageBucket.views,
                        AnalyticsPageBucket.uniques,
                        AnalyticsPageBucket.sum_ms,
                    ).where(
                        AnalyticsPageBucket.period == period,
                        AnalyticsPageBucket.dimension == "total",
                        AnalyticsPageBucket.bucket >= start_bucket,
                    )
                )
            ).all()
            page_by_bucket: dict[int, tuple[int, int]] = {}
            total_views = 0
            total_uniques = 0
            total_page_ms = 0.0
            for b, v, u, s_ms in page_rows:
                iv, iu = int(v or 0), int(u or 0)
                page_by_bucket[int(b)] = (iv, iu)
                total_views += iv
                total_uniques += iu
                total_page_ms += float(s_ms or 0.0)

            op_rows = (
                await sess.execute(
                    select(
                        AnalyticsOperationBucket.bucket,
                        AnalyticsOperationBucket.count,
                        AnalyticsOperationBucket.error_count,
                    ).where(
                        AnalyticsOperationBucket.period == period,
                        AnalyticsOperationBucket.category == "total",
                        AnalyticsOperationBucket.bucket >= start_bucket,
                    )
                )
            ).all()
            op_by_bucket: dict[int, tuple[int, int]] = {}
            total_ops = 0
            total_errs = 0
            for b, c, e in op_rows:
                ic, ie = int(c or 0), int(e or 0)
                op_by_bucket[int(b)] = (ic, ie)
                total_ops += ic
                total_errs += ie

            active_users = await _count_active_users(sess, start_bucket)
            top_pages = await _top_dimension(
                sess,
                period=period,
                start_bucket=start_bucket,
                dimension="page",
                total_views=total_views,
                limit=8,
            )
            top_referrers = await _top_dimension(
                sess,
                period=period,
                start_bucket=start_bucket,
                dimension="referrer",
                total_views=total_views,
                limit=8,
            )
            categories = await _category_totals(sess, period=period, start_bucket=start_bucket)

    return OverviewSummary(
        window=key,
        page_views=total_views,
        unique_visitors=total_uniques,
        active_users=active_users,
        avg_page_ms=round(total_page_ms / total_views, 1) if total_views > 0 else 0.0,
        total_operations=total_ops,
        operation_errors=total_errs,
        operation_error_rate_pct=round((total_errs / total_ops) * 100.0, 1)
        if total_ops > 0
        else 0.0,
        page_series=_build_series(start_bucket, end_bucket, period, page_by_bucket),
        operation_series=_build_series(start_bucket, end_bucket, period, op_by_bucket),
        top_pages=top_pages,
        top_referrers=top_referrers,
        category_totals=categories,
    )


async def pages_summary(window: str = "7d") -> PagesSummary:
    """Return full page-visit, referrer, UTM, and audience breakdowns for ``window``."""
    key, period, start_bucket, end_bucket = _window_bounds(window)
    with recording_paused():
        async with db.session(read_only=True) as sess:
            page_rows = (
                await sess.execute(
                    select(
                        AnalyticsPageBucket.bucket,
                        AnalyticsPageBucket.views,
                        AnalyticsPageBucket.uniques,
                        AnalyticsPageBucket.sum_ms,
                    ).where(
                        AnalyticsPageBucket.period == period,
                        AnalyticsPageBucket.dimension == "total",
                        AnalyticsPageBucket.bucket >= start_bucket,
                    )
                )
            ).all()
            by_bucket: dict[int, tuple[int, int]] = {}
            total_views = 0
            total_uniques = 0
            total_ms = 0.0
            for b, v, u, s_ms in page_rows:
                iv, iu = int(v or 0), int(u or 0)
                by_bucket[int(b)] = (iv, iu)
                total_views += iv
                total_uniques += iu
                total_ms += float(s_ms or 0.0)

            top_pages = await _top_dimension(
                sess,
                period=period,
                start_bucket=start_bucket,
                dimension="page",
                total_views=total_views,
                limit=15,
            )
            top_routes = await _top_dimension(
                sess,
                period=period,
                start_bucket=start_bucket,
                dimension="route",
                total_views=total_views,
                limit=15,
            )
            referrers = await _top_dimension(
                sess,
                period=period,
                start_bucket=start_bucket,
                dimension="referrer",
                total_views=total_views,
                limit=10,
            )
            utm_sources = await _top_dimension(
                sess,
                period=period,
                start_bucket=start_bucket,
                dimension="utm_source",
                total_views=total_views,
                limit=10,
            )
            utm_mediums = await _top_dimension(
                sess,
                period=period,
                start_bucket=start_bucket,
                dimension="utm_medium",
                total_views=total_views,
                limit=10,
            )
            utm_campaigns = await _top_dimension(
                sess,
                period=period,
                start_bucket=start_bucket,
                dimension="utm_campaign",
                total_views=total_views,
                limit=10,
            )
            devices = await _top_dimension(
                sess,
                period=period,
                start_bucket=start_bucket,
                dimension="device",
                total_views=total_views,
                limit=6,
            )
            browsers = await _top_dimension(
                sess,
                period=period,
                start_bucket=start_bucket,
                dimension="browser",
                total_views=total_views,
                limit=8,
            )
            operating_systems = await _top_dimension(
                sess,
                period=period,
                start_bucket=start_bucket,
                dimension="os",
                total_views=total_views,
                limit=8,
            )
            locales = await _top_dimension(
                sess,
                period=period,
                start_bucket=start_bucket,
                dimension="locale",
                total_views=total_views,
                limit=8,
            )

    return PagesSummary(
        window=key,
        page_views=total_views,
        unique_visitors=total_uniques,
        avg_page_ms=round(total_ms / total_views, 1) if total_views > 0 else 0.0,
        series=_build_series(start_bucket, end_bucket, period, by_bucket),
        top_pages=top_pages,
        top_routes=top_routes,
        referrers=referrers,
        utm_sources=utm_sources,
        utm_mediums=utm_mediums,
        utm_campaigns=utm_campaigns,
        devices=devices,
        browsers=browsers,
        operating_systems=operating_systems,
        locales=locales,
    )


async def operations_summary(window: str = "7d", *, category: str = "") -> OperationsSummary:
    """Return operational analytics for ``window``, optionally filtered by ``category``."""
    key, period, start_bucket, end_bucket = _window_bounds(window)
    active_cat = sanitize_text(category, max_bytes=32).lower()
    with recording_paused():
        async with db.session(read_only=True) as sess:
            series_cat = active_cat if active_cat else "total"
            series_stmt = (
                select(
                    AnalyticsOperationBucket.bucket,
                    func.sum(AnalyticsOperationBucket.count),
                    func.sum(AnalyticsOperationBucket.error_count),
                )
                .where(
                    AnalyticsOperationBucket.period == period,
                    AnalyticsOperationBucket.category == series_cat,
                    AnalyticsOperationBucket.bucket >= start_bucket,
                )
                .group_by(AnalyticsOperationBucket.bucket)
            )
            series_rows = (await sess.execute(series_stmt)).all()
            by_bucket: dict[int, tuple[int, int]] = {}
            total_ops = 0
            total_errs = 0
            for b, c, e in series_rows:
                ic, ie = int(c or 0), int(e or 0)
                by_bucket[int(b)] = (ic, ie)
                total_ops += ic
                total_errs += ie

            categories = await _category_totals(sess, period=period, start_bucket=start_bucket)

            detail_stmt = select(
                AnalyticsOperationBucket.category,
                AnalyticsOperationBucket.key,
                func.sum(AnalyticsOperationBucket.count).label("cnt"),
                func.sum(AnalyticsOperationBucket.error_count).label("errs"),
                func.sum(AnalyticsOperationBucket.sum_value).label("sum_val"),
                func.max(AnalyticsOperationBucket.max_value).label("max_val"),
            ).where(
                AnalyticsOperationBucket.period == period,
                AnalyticsOperationBucket.bucket >= start_bucket,
            )
            if active_cat:
                detail_stmt = detail_stmt.where(AnalyticsOperationBucket.category == active_cat)
            else:
                detail_stmt = detail_stmt.where(AnalyticsOperationBucket.category != "total")
            detail_stmt = (
                detail_stmt.group_by(
                    AnalyticsOperationBucket.category,
                    AnalyticsOperationBucket.key,
                )
                .order_by(desc("cnt"))
                .limit(50)
            )
            detail_rows = (await sess.execute(detail_stmt)).all()

    rows: list[OperationRow] = []
    for cat, op_key, cnt, errs, sum_val, max_val in detail_rows:
        c = int(cnt or 0)
        e = int(errs or 0)
        rows.append(
            OperationRow(
                category=str(cat),
                key=str(op_key),
                count=c,
                error_count=e,
                error_rate_pct=round((e / c) * 100.0, 1) if c > 0 else 0.0,
                avg_value=round(float(sum_val or 0.0) / c, 1) if c > 0 else 0.0,
                max_value=round(float(max_val or 0.0), 1),
            )
        )

    return OperationsSummary(
        window=key,
        active_category=active_cat,
        total_operations=total_ops,
        operation_errors=total_errs,
        operation_error_rate_pct=round((total_errs / total_ops) * 100.0, 1)
        if total_ops > 0
        else 0.0,
        series=_build_series(start_bucket, end_bucket, period, by_bucket),
        categories=categories,
        rows=rows,
    )


async def prune_before(days: int) -> int:
    """Delete rollup buckets and daily uniques older than ``days``. Returns deleted row count."""
    cutoff_dt = now() - timedelta(days=max(1, int(days)))
    cutoff_ts = int(cutoff_dt.timestamp())
    cutoff_day = cutoff_dt.astimezone(UTC).strftime("%Y-%m-%d")
    with recording_paused():
        async with db.session() as sess:
            r1 = await sess.execute(
                delete(AnalyticsPageBucket).where(AnalyticsPageBucket.bucket < cutoff_ts)
            )
            r2 = await sess.execute(
                delete(AnalyticsOperationBucket).where(AnalyticsOperationBucket.bucket < cutoff_ts)
            )
            r3 = await sess.execute(
                delete(AnalyticsDailyUnique).where(AnalyticsDailyUnique.day < cutoff_day)
            )
            return (
                int(getattr(r1, "rowcount", 0) or 0)
                + int(getattr(r2, "rowcount", 0) or 0)
                + int(getattr(r3, "rowcount", 0) or 0)
            )


async def clear_all() -> int:
    """Delete all analytics rollups and daily uniques. Returns deleted row count."""
    with recording_paused():
        async with db.session() as sess:
            r1 = await sess.execute(delete(AnalyticsPageBucket))
            r2 = await sess.execute(delete(AnalyticsOperationBucket))
            r3 = await sess.execute(delete(AnalyticsDailyUnique))
            return (
                int(getattr(r1, "rowcount", 0) or 0)
                + int(getattr(r2, "rowcount", 0) or 0)
                + int(getattr(r3, "rowcount", 0) or 0)
            )
