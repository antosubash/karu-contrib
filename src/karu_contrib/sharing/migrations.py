"""Migrations for ``karu_contrib.sharing``."""

from __future__ import annotations

from karu.migrate import Migration
from karu.schema import Blueprint, Schema

from karu_contrib.sharing.models import TABLE_NAME

__all__ = ["MIGRATIONS", "create_sharing_tables", "sharing_migration"]


def _define_resource_shares(t: Blueprint) -> None:
    t.id()
    t.string("resource_type", 100).index()
    t.string("resource_id", 255).index()
    t.string("subject_type", 64).index()
    t.string("subject_id", 255).index()
    t.string("role", 64)
    t.string("granted_by", 255).nullable()
    t.timestamp_tz("expires_at").nullable().index()
    t.timestamp_tz("created_at")
    t.timestamp_tz("updated_at")
    t.unique("resource_type", "resource_id", "subject_type", "subject_id")
    t.index("subject_type", "subject_id", "resource_type")
    t.index("resource_type", "resource_id")


async def create_sharing_tables(schema: Schema) -> None:
    """Create the ``sharing_resource_shares`` table."""
    await schema.create(TABLE_NAME, _define_resource_shares)


def sharing_migration() -> Migration:
    """Return the initial migration creating the resource sharing table."""
    return Migration(
        name="sharing_0001_create_resource_shares",
        up=create_sharing_tables,
    )


MIGRATIONS: tuple[Migration, ...] = (sharing_migration(),)
