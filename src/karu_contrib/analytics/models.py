"""SQLAlchemy ORM models for ``karu_contrib.analytics`` tables."""

from __future__ import annotations

from sqlalchemy import BigInteger, Float, Index, Integer, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

__all__ = [
    "AnalyticsBase",
    "AnalyticsDailyUnique",
    "AnalyticsOperationBucket",
    "AnalyticsPageBucket",
]


class AnalyticsBase(DeclarativeBase):
    """Base class for tables owned by ``karu_contrib.analytics``."""


class AnalyticsPageBucket(AnalyticsBase):
    """Hourly and daily page-visit rollups across dimensions (page, route, referrer, etc.)."""

    __tablename__ = "analytics_page_buckets"
    __table_args__ = (
        Index("ix_analytics_page_buckets_period_dim_bucket", "period", "dimension", "bucket"),
    )

    bucket: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    period: Mapped[int] = mapped_column(Integer, primary_key=True)
    dimension: Mapped[str] = mapped_column(String(32), primary_key=True)
    key_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    key: Mapped[str] = mapped_column(String(500))
    views: Mapped[int] = mapped_column(BigInteger)
    uniques: Mapped[int] = mapped_column(BigInteger)
    sum_ms: Mapped[float] = mapped_column(Float)
    max_ms: Mapped[float] = mapped_column(Float)


class AnalyticsOperationBucket(AnalyticsBase):
    """Hourly and daily operational rollups (HTTP, jobs, schedule, workflows, auth, AI, custom)."""

    __tablename__ = "analytics_operation_buckets"
    __table_args__ = (
        Index("ix_analytics_op_buckets_period_cat_bucket", "period", "category", "bucket"),
    )

    bucket: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    period: Mapped[int] = mapped_column(Integer, primary_key=True)
    category: Mapped[str] = mapped_column(String(32), primary_key=True)
    key_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    key: Mapped[str] = mapped_column(String(500))
    count: Mapped[int] = mapped_column(BigInteger)
    error_count: Mapped[int] = mapped_column(BigInteger)
    sum_value: Mapped[float] = mapped_column(Float)
    max_value: Mapped[float] = mapped_column(Float)


class AnalyticsDailyUnique(AnalyticsBase):
    """Compact daily deduplication set for cookieless unique visitors and active users."""

    __tablename__ = "analytics_daily_uniques"
    __table_args__ = (Index("ix_analytics_daily_uniques_scope_day", "scope", "day"),)

    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    scope: Mapped[str] = mapped_column(String(32), primary_key=True)
    hash: Mapped[str] = mapped_column(String(64), primary_key=True)
