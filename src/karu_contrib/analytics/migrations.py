"""Database migrations for ``karu_contrib.analytics``, oldest first."""

from __future__ import annotations

from karu.migrate import Migration
from karu.schema import Blueprint, Schema

__all__ = ["MIGRATIONS"]


def _define_page_buckets(t: Blueprint) -> None:
    t.big_integer("bucket")
    t.integer("period")
    t.string("dimension", length=32)
    t.string("key_hash", length=64)
    t.string("key", length=500)
    t.big_integer("views")
    t.big_integer("uniques")
    t.float_("sum_ms")
    t.float_("max_ms")
    t.primary("bucket", "period", "dimension", "key_hash")
    t.index(["period", "dimension", "bucket"])


async def _create_page_buckets(schema: Schema) -> None:
    await schema.create("analytics_page_buckets", _define_page_buckets)


def _define_operation_buckets(t: Blueprint) -> None:
    t.big_integer("bucket")
    t.integer("period")
    t.string("category", length=32)
    t.string("key_hash", length=64)
    t.string("key", length=500)
    t.big_integer("count")
    t.big_integer("error_count")
    t.float_("sum_value")
    t.float_("max_value")
    t.primary("bucket", "period", "category", "key_hash")
    t.index(["period", "category", "bucket"])


async def _create_operation_buckets(schema: Schema) -> None:
    await schema.create("analytics_operation_buckets", _define_operation_buckets)


def _define_daily_uniques(t: Blueprint) -> None:
    t.string("day", length=10)
    t.string("scope", length=32)
    t.string("hash", length=64)
    t.primary("day", "scope", "hash")
    t.index(["scope", "day"])


async def _create_daily_uniques(schema: Schema) -> None:
    await schema.create("analytics_daily_uniques", _define_daily_uniques)


MIGRATIONS: tuple[Migration, ...] = (
    Migration(name="analytics_0001_create_analytics_page_buckets", up=_create_page_buckets),
    Migration(
        name="analytics_0002_create_analytics_operation_buckets",
        up=_create_operation_buckets,
    ),
    Migration(name="analytics_0003_create_analytics_daily_uniques", up=_create_daily_uniques),
)
