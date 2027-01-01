"""Multi-node parity and cluster-readiness tests across karu-contrib modules."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import secrets
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from karu import App, Options, Routes, db
from karu.auth import ModelUsers
from karu.cache import cache_migration
from karu.config import Env
from karu.migrate import Migration
from karu.queue import queue_migration
from karu.schedule import Schedule
from karu.schema import Blueprint, Schema
from karu.session import create_sessions_table
from karu.settings import settings_migration
from karu.storage import MemoryDisk
from karu.testing import TestClient, two_apps
from karu.web import Request, Response
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from karu_contrib.admin import AdminPackage
from karu_contrib.analytics import (
    ANALYTICS_RECORDING,
    AnalyticsPackage,
    overview_summary,
    track,
)
from karu_contrib.analytics import (
    flush as flush_analytics,
)
from karu_contrib.content import Collection, ContentPackage
from karu_contrib.ml import MLPackage, ModelRegistry, ModelSpec, stage_artifact
from karu_contrib.monitor import MONITOR_RECORDING, MonitorPackage
from karu_contrib.monitor.store import list_entries
from karu_contrib.pages import PagesPackage
from karu_contrib.sharing import SharingPackage, grant, has_access, revoke, where_accessible
from karu_contrib.teams import TeamsPackage


class _MultiNodeBase(DeclarativeBase):
    pass


class _ClusterUser(_MultiNodeBase):
    __tablename__ = "mn_users"

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    email: Mapped[str] = mapped_column(sa.String(255), unique=True)
    name: Mapped[str] = mapped_column(sa.String(255))
    password_hash: Mapped[str] = mapped_column(sa.String(255), default="")
    remember_tok: Mapped[str | None] = mapped_column(sa.String(255), nullable=True, default=None)

    def auth_id(self) -> int:
        return self.id

    def auth_password(self) -> str:
        return self.password_hash

    def remember_token(self) -> str | None:
        return self.remember_tok

    def set_remember_token(self, token: str | None) -> None:
        self.remember_tok = token


class _SharedDoc(_MultiNodeBase):
    __tablename__ = "mn_docs"

    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    title: Mapped[str] = mapped_column(sa.String(255), nullable=False)


def _sessions_migration() -> Migration:
    async def up(s: Schema) -> None:
        await create_sessions_table(s)

    return Migration(name="00000000000001_sessions", up=up)


def _shared_doc_migration() -> Migration:
    def _define(t: Blueprint) -> None:
        t.id()
        t.integer("user_id")
        t.string("title", 255)

    async def up(s: Schema) -> None:
        await s.create("mn_docs", _define)

    return Migration(name="00000000000002_mn_docs", up=up)


def _shared_env(db_path: Path) -> dict[str, str]:
    key = "base64:" + base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    return {
        "APP_ENV": "testing",
        "APP_KEY": key,
        "DB_URL": f"sqlite+aiosqlite:///{db_path}",
        "CACHE_DRIVER": "database",
        "SETTINGS_STORE": "database",
        "SESSION_DRIVER": "database",
        "QUEUE_DRIVER": "database",
    }


def _infra_migrations() -> tuple[Migration, ...]:
    return (
        cache_migration(),
        settings_migration(),
        queue_migration(),
        _sessions_migration(),
    )


async def test_analytics_multi_node_concurrent_flush_and_settings_propagation(
    tmp_path: Path,
) -> None:
    """Two nodes flush analytics concurrently and propagate analytics.recording immediately."""
    db_path = tmp_path / "analytics_cluster.sqlite"
    env = _shared_env(db_path)

    def _routes(r: Any) -> None:
        async def home(_request: Request) -> Response:
            return Response(body=b"<html><body>Home</body></html>", media_type="text/html")

        r.get("/hello", home)

    def _options() -> Options:
        return Options(
            routes=Routes(web=_routes),
            migrations=_infra_migrations(),
            packages=(AnalyticsPackage(flush_interval=300.0),),
        )

    async with two_apps(_options, env=env) as (node_a, node_b):
        await node_a.app.migrator().run()

        shared_ua = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120.0.0.0"
        other_ua = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) Firefox/121.0"

        # Same visitor hits Node A and Node B; distinct visitors hit Node A and Node B.
        resp_a1 = await node_a.get("/hello", headers={"user-agent": shared_ua})
        resp_b1 = await node_b.get("/hello", headers={"user-agent": shared_ua})
        resp_b2 = await node_b.get("/hello", headers={"user-agent": other_ua})
        assert resp_a1.status_code == 200
        assert resp_b1.status_code == 200
        assert resp_b2.status_code == 200

        async with node_a.scope():
            assert await track("checkout.completed", value=10.0)
        async with node_b.scope():
            assert await track("checkout.completed", value=20.0)
            assert await track("checkout.completed", value=30.0)

        async def _flush_on(client: TestClient) -> int:
            async with client.scope():
                return await flush_analytics()

        flushed_a, flushed_b = await asyncio.gather(_flush_on(node_a), _flush_on(node_b))
        assert flushed_a > 0
        assert flushed_b > 0

        # Both nodes see combined page views (3), deduplicated daily uniques (2),
        # and combined custom operations (3).
        async with node_a.scope():
            summary_a = await overview_summary("24h")
        async with node_b.scope():
            summary_b = await overview_summary("24h")

        for summary in (summary_a, summary_b):
            assert summary.page_views == 3
            assert summary.unique_visitors == 2
            custom_cats = [c for c in summary.category_totals if c.category == "custom"]
            assert len(custom_cats) == 1
            assert custom_cats[0].count == 3

        # Pausing analytics.recording on Node A immediately stops recording on Node B.
        async with node_a.scope():
            await node_a.app.settings.set(ANALYTICS_RECORDING, False)

        resp_b3 = await node_b.get("/hello", headers={"user-agent": other_ua})
        assert resp_b3.status_code == 200
        async with node_b.scope():
            assert await track("checkout.completed", value=99.0) is False
            flushed_after_pause = await flush_analytics()
        assert flushed_after_pause == 0

        async with node_b.scope():
            summary_after = await overview_summary("24h")
        assert summary_after.page_views == 3


async def test_monitor_multi_node_shared_entries_and_settings_propagation(
    tmp_path: Path,
) -> None:
    """Two nodes record requests into one DB and propagate monitor.recording immediately."""
    db_path = tmp_path / "monitor_cluster.sqlite"
    env = _shared_env(db_path)

    def _routes(r: Any) -> None:
        async def ping_a(_request: Request) -> Response:
            return Response(body=b"ok-a", media_type="text/plain")

        async def ping_b(_request: Request) -> Response:
            return Response(body=b"ok-b", media_type="text/plain")

        r.get("/ping-a", ping_a)
        r.get("/ping-b", ping_b)

    def _options() -> Options:
        return Options(
            routes=Routes(web=_routes),
            migrations=_infra_migrations(),
            packages=(MonitorPackage(),),
        )

    async with two_apps(_options, env=env) as (node_a, node_b):
        await node_a.app.migrator().run()

        assert (await node_a.get("/ping-a")).status_code == 200
        assert (await node_b.get("/ping-b")).status_code == 200

        async with node_b.scope():
            entries = await list_entries("request", limit=20)
        summaries = [e.summary for e in entries]
        assert any("/ping-a" in s for s in summaries)
        assert any("/ping-b" in s for s in summaries)
        before_count = len(entries)

        # Pausing monitor.recording on Node A immediately stops recording on Node B.
        async with node_a.scope():
            await node_a.app.settings.set(MONITOR_RECORDING, False)

        assert (await node_b.get("/ping-b")).status_code == 200
        async with node_b.scope():
            entries_after = await list_entries("request", limit=20)
        assert len(entries_after) == before_count


async def test_sharing_multi_node_read_after_write_consistency(tmp_path: Path) -> None:
    """Node A grants/updates/revokes shares; Node B immediately sees consistent access."""
    db_path = tmp_path / "sharing_cluster.sqlite"
    env = _shared_env(db_path)

    def _options() -> Options:
        return Options(
            migrations=(*_infra_migrations(), _shared_doc_migration()),
            packages=(SharingPackage(roles={"editor": ["viewer"], "viewer": []}),),
        )

    async with two_apps(_options, env=env) as (node_a, node_b):
        await node_a.app.migrator().run()

        # Seed a document owned by user 1.
        async with node_a.scope(), db.session() as session:
            doc = _SharedDoc(id=42, user_id=1, title="Quarterly Plan")
            session.add(doc)

        # Node A grants viewer access to user 2.
        async with node_a.scope():
            await grant(("mn_docs", "42"), ("user", "2"), "viewer", granted_by="1")

        # Node B immediately sees viewer access and where_accessible().
        async with node_b.scope():
            assert await has_access(("mn_docs", "42"), ("user", "2"), role="viewer") is True
            assert await has_access(("mn_docs", "42"), ("user", "2"), role="editor") is False
            async with db.session(read_only=True) as session:
                stmt = where_accessible(
                    sa.select(_SharedDoc),
                    _SharedDoc,
                    ("user", "2"),
                    role="viewer",
                )
                docs = list((await session.execute(stmt)).scalars().all())
            assert [d.id for d in docs] == [42]

        # Node A upgrades share to editor; Node B sees editor access immediately.
        async with node_a.scope():
            await grant(("mn_docs", "42"), ("user", "2"), "editor", granted_by="1")

        async with node_b.scope():
            assert await has_access(("mn_docs", "42"), ("user", "2"), role="editor") is True
            assert await has_access(("mn_docs", "42"), ("user", "2"), role="viewer") is True

        # Node A revokes share; Node B immediately denies access.
        async with node_a.scope():
            assert await revoke(("mn_docs", "42"), ("user", "2")) is True

        async with node_b.scope():
            assert await has_access(("mn_docs", "42"), ("user", "2")) is False
            async with db.session(read_only=True) as session:
                stmt = where_accessible(
                    sa.select(_SharedDoc),
                    _SharedDoc,
                    ("user", "2"),
                )
                docs = list((await session.execute(stmt)).scalars().all())
            assert docs == []


async def test_ml_multi_node_isolated_artifact_staging_and_group_scoping() -> None:
    """Two nodes concurrently stage the same artifact into isolated dirs and obey KARU_ML_GROUPS."""
    shared_disk = MemoryDisk()
    payload = b"ONNX-MOCK-WEIGHTS-" * 256
    digest = hashlib.sha256(payload).hexdigest()
    await shared_disk.put("models/wheat_v1.onnx", payload)

    staged_a, staged_b = await asyncio.gather(
        stage_artifact(shared_disk, "models/wheat_v1.onnx", expected_sha256=digest),
        stage_artifact(shared_disk, "models/wheat_v1.onnx", expected_sha256=digest),
    )
    try:
        assert staged_a.directory != staged_b.directory
        assert staged_a.path != staged_b.path
        assert staged_a.sha256 == digest
        assert staged_b.sha256 == digest
        assert staged_a.path.read_bytes() == payload
        assert staged_b.path.read_bytes() == payload

        # Cleaning up Node A's staged artifact must not disturb Node B's copy.
        staged_a.cleanup()
        assert not staged_a.path.exists()
        assert staged_b.path.exists()
        assert staged_b.path.read_bytes() == payload
    finally:
        staged_a.cleanup()
        staged_b.cleanup()

    # Role scoping via KARU_ML_GROUPS across two isolated App instances + clean lease drain.
    unloaded_events: list[str] = []

    def _spec_web() -> ModelSpec[int, int]:
        return ModelSpec(
            name="web_classifier",
            loader=lambda: lambda x: x + 1,
            unloader=lambda _m: unloaded_events.append("web_classifier"),
            groups=("web",),
            load_mode="eager",
        )

    def _spec_gpu() -> ModelSpec[int, int]:
        return ModelSpec(
            name="gpu_embedder",
            loader=lambda: lambda x: x * 10,
            unloader=lambda _m: unloaded_events.append("gpu_embedder"),
            groups=("gpu",),
            load_mode="eager",
        )

    opts_web = Options(packages=(MLPackage(models=(_spec_web(), _spec_gpu())),))
    opts_gpu = Options(packages=(MLPackage(models=(_spec_web(), _spec_gpu())),))

    async with (
        TestClient(opts_web, env={"KARU_ML_GROUPS": "web"}) as web_node,
        TestClient(opts_gpu, env={"KARU_ML_GROUPS": "gpu"}) as gpu_node,
    ):
        web_reg = web_node.app.services_of(ModelRegistry)
        gpu_reg = gpu_node.app.services_of(ModelRegistry)

        assert web_reg.model_statuses() == {"web_classifier": "ok", "gpu_embedder": "skipped"}
        assert gpu_reg.model_statuses() == {"web_classifier": "skipped", "gpu_embedder": "ok"}

        assert await web_reg.predict("web_classifier", 41) == 42
        assert await gpu_reg.predict("gpu_embedder", 4) == 40

    # Both nodes drained their active leases and ran their unloaders cleanly on shutdown.
    assert sorted(unloaded_events) == ["gpu_embedder", "web_classifier"]


def test_scheduled_upkeep_tasks_are_cluster_safe() -> None:
    """All contrib scheduled upkeep tasks declare without_overlapping() and on_one_server()."""
    from karu_contrib.analytics.package import _schedule_prune as analytics_schedule
    from karu_contrib.content.package import _register_schedule as content_schedule
    from karu_contrib.monitor.package import _schedule_prune as monitor_schedule
    from karu_contrib.pages.package import _register_schedule as pages_schedule

    schedule = Schedule()
    analytics_schedule(schedule)
    monitor_schedule(schedule)
    pages_schedule(schedule)
    content_schedule(schedule)

    tasks = schedule.tasks
    assert len(tasks) == 4
    for task in tasks:
        assert task._overlap is True, f"{task.display_name()} must use without_overlapping()"
        assert task._on_one_server is True, f"{task.display_name()} must use on_one_server()"


def test_all_contrib_packages_pass_app_cluster_startup_validation() -> None:
    """Booting with APP_CLUSTER=true + PostgreSQL + shared drivers succeeds for all packages."""
    key = "base64:" + base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    env = Env(
        {
            "APP_ENV": "production",
            "APP_KEY": key,
            "APP_CLUSTER": "true",
            "DB_URL": "postgresql+psycopg://user:pass@localhost:5432/karu_cluster",
            "CACHE_DRIVER": "database",
            "SESSION_DRIVER": "database",
            "QUEUE_DRIVER": "database",
            "SETTINGS_STORE": "database",
            "TRUSTED_HOSTS": "example.com",
        }
    )
    app = App(
        Options(
            env=env,
            users=ModelUsers(_ClusterUser),
            packages=(
                AdminPackage(),
                AnalyticsPackage(),
                MonitorPackage(),
                PagesPackage(),
                ContentPackage(collections=(Collection(slug="blog", label="Blog"),)),
                SharingPackage(),
                TeamsPackage(),
                MLPackage(),
            ),
        )
    )
    assert app.config.app.cluster is True
    assert app.config.cache.driver == "database"
    assert app.config.session.driver == "database"
    assert app.config.queue.driver == "database"
