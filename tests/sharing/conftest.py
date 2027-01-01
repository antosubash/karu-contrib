"""Fixtures and sample models for ``karu_contrib.sharing`` tests."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from dataclasses import dataclass
from uuid import UUID

import karu
import pytest
import sqlalchemy as sa
from karu import Options, orm
from karu.config import read_testing_env
from karu.migrate import Migration
from karu.schema import Blueprint, Schema
from karu.testing import TestClient, postgres_schema
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from karu_contrib.sharing import SharingPackage


class SampleBase(orm.Model, DeclarativeBase):
    """Test-only declarative base for sample shared models."""


class Document(SampleBase):
    """Integer-PK model owned by a user."""

    __tablename__ = "sample_documents"

    id: Mapped[int] = mapped_column(primary_key=True, init=False)
    user_id: Mapped[int] = mapped_column(sa.Integer)
    title: Mapped[str] = mapped_column(sa.String(100))


class Project(SampleBase):
    """UUID-PK model owned by a string user_id."""

    __tablename__ = "sample_projects"

    id: Mapped[UUID] = mapped_column(orm.Uuid, primary_key=True)
    owner_id: Mapped[str] = mapped_column(sa.String(64))
    name: Mapped[str] = mapped_column(sa.String(100))


class Note(SampleBase):
    """String-PK model with no owner column."""

    __tablename__ = "sample_notes"

    id: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    body: Mapped[str] = mapped_column(sa.String(200))


@dataclass(frozen=True, slots=True)
class SampleUser:
    """Minimal Authenticatable-like user object for tests."""

    id: int
    email: str = "user@example.com"

    def auth_id(self) -> int:
        return self.id


def _define_documents(t: Blueprint) -> None:
    t.id()
    t.integer("user_id")
    t.string("title", 100)


def _define_projects(t: Blueprint) -> None:
    t.uuid().primary()
    t.string("owner_id", 64)
    t.string("name", 100)


def _define_notes(t: Blueprint) -> None:
    t.string("id", 64).primary()
    t.string("body", 200)


async def _create_sample_tables(schema: Schema) -> None:
    await schema.create("sample_documents", _define_documents)
    await schema.create("sample_projects", _define_projects)
    await schema.create("sample_notes", _define_notes)


SAMPLE_MIGRATION = Migration(name="0001_create_sample_tables", up=_create_sample_tables)

ROLE_HIERARCHY: dict[str, tuple[str, ...]] = {
    "owner": ("editor",),
    "editor": ("viewer",),
    "viewer": (),
}


def make_options(
    package: SharingPackage | None = None,
    *,
    db_url: str = "sqlite+aiosqlite:///:memory:",
    include_package: bool = True,
) -> Options:
    """Build Karu ``Options`` configured with ``SharingPackage`` and sample tables."""
    packages: tuple[karu.Package, ...] = ()
    if include_package:
        packages = (package if package is not None else SharingPackage(),)
    return Options(
        env=read_testing_env({"DB_URL": db_url}),
        packages=packages,
        migrations=(SAMPLE_MIGRATION,),
    )


@pytest.fixture(params=["sqlite", "postgresql"])
async def database(request: pytest.FixtureRequest) -> AsyncGenerator[str]:
    """Empty database URL for SQLite and PostgreSQL."""
    if request.param == "sqlite":
        yield "sqlite+aiosqlite:///:memory:"
        return
    async with postgres_schema() as url:
        yield url


@pytest.fixture
async def client(database: str) -> AsyncGenerator[TestClient]:
    """TestClient with SharingPackage (no role hierarchy) and migrated tables."""
    async with (
        TestClient(make_options(db_url=database)) as test_client,
        test_client.refresh_database(),
    ):
        yield test_client


@pytest.fixture
async def hierarchical_client(database: str) -> AsyncGenerator[TestClient]:
    """TestClient with SharingPackage configured with owner -> editor -> viewer hierarchy."""
    pkg = SharingPackage(roles=ROLE_HIERARCHY)
    async with (
        TestClient(make_options(pkg, db_url=database)) as test_client,
        test_client.refresh_database(),
    ):
        yield test_client
