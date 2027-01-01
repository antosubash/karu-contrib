"""Tests for SQLAlchemy query helpers (where_accessible and shared_resource_ids_subquery)."""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest
import sqlalchemy as sa
from karu import db
from karu.dates import now
from karu.testing import TestClient
from sharing.conftest import Document, Note, Project, SampleUser

from karu_contrib.sharing import grant, shared_resource_ids_subquery, where_accessible


async def test_where_accessible_owned_shared_expired_and_roles(client: TestClient) -> None:
    alice = SampleUser(id=1)
    bob = SampleUser(id=2)

    async with db.session() as session:
        owned = Document(user_id=alice.id, title="Alice Owned")
        shared_viewer = Document(user_id=bob.id, title="Shared Viewer")
        shared_editor = Document(user_id=bob.id, title="Shared Editor")
        shared_expired = Document(user_id=bob.id, title="Shared Expired")
        private_bob = Document(user_id=bob.id, title="Private Bob")
        session.add_all([owned, shared_viewer, shared_editor, shared_expired, private_bob])
        await session.flush()

    await grant(shared_viewer, alice, "viewer")
    await grant(shared_editor, alice, "editor")
    await grant(shared_expired, alice, "editor", expires_at=now() + timedelta(minutes=10))

    # Before expiry: alice sees owned + all 3 shared docs (not private_bob)
    async with db.session(read_only=True) as session:
        stmt = where_accessible(sa.select(Document).order_by(Document.id), Document, alice)
        titles = [d.title for d in (await session.execute(stmt)).scalars().all()]
    assert titles == ["Alice Owned", "Shared Viewer", "Shared Editor", "Shared Expired"]

    # Role filter: owned + editor shares (excludes viewer-only share)
    async with db.session(read_only=True) as session:
        stmt = where_accessible(
            sa.select(Document).order_by(Document.id),
            Document,
            alice,
            roles=("editor",),
        )
        titles = [d.title for d in (await session.execute(stmt)).scalars().all()]
    assert titles == ["Alice Owned", "Shared Editor", "Shared Expired"]

    # Travel past expiry: shared_expired disappears automatically
    client.travel(timedelta(minutes=15))
    async with db.session(read_only=True) as session:
        stmt = where_accessible(sa.select(Document).order_by(Document.id), Document, alice)
        titles = [d.title for d in (await session.execute(stmt)).scalars().all()]
    assert titles == ["Alice Owned", "Shared Viewer", "Shared Editor"]

    # Subquery directly returns only active shared IDs (not owned)
    async with db.session(read_only=True) as session:
        subq = shared_resource_ids_subquery(Document, alice, roles=("viewer",))
        ids = list((await session.execute(subq)).scalars().all())
    assert ids == [str(shared_viewer.id)]


async def test_where_accessible_respects_role_hierarchy(
    hierarchical_client: TestClient,
) -> None:
    alice = SampleUser(id=1)
    bob = SampleUser(id=2)

    async with db.session() as session:
        d_owner = Document(user_id=bob.id, title="Owner Share")
        d_editor = Document(user_id=bob.id, title="Editor Share")
        d_viewer = Document(user_id=bob.id, title="Viewer Share")
        session.add_all([d_owner, d_editor, d_viewer])
        await session.flush()

    await grant(d_owner, alice, "owner")
    await grant(d_editor, alice, "editor")
    await grant(d_viewer, alice, "viewer")

    # Requesting role="editor" matches both "owner" and "editor" shares
    async with db.session(read_only=True) as session:
        stmt = where_accessible(
            sa.select(Document).order_by(Document.id),
            Document,
            alice,
            role="editor",
        )
        titles = [d.title for d in (await session.execute(stmt)).scalars().all()]
    assert titles == ["Owner Share", "Editor Share"]

    # Requesting role="viewer" matches all three
    async with db.session(read_only=True) as session:
        stmt = where_accessible(
            sa.select(Document).order_by(Document.id),
            Document,
            alice,
            role="viewer",
        )
        titles = [d.title for d in (await session.execute(stmt)).scalars().all()]
    assert titles == ["Owner Share", "Editor Share", "Viewer Share"]


async def test_where_accessible_uuid_and_no_owner_column_and_team_subject(
    client: TestClient,
) -> None:
    p_owned_id = uuid4()
    p_shared_id = uuid4()
    p_other_id = uuid4()

    async with db.session() as session:
        session.add_all(
            [
                Project(id=p_owned_id, owner_id="u1", name="Owned UUID"),
                Project(id=p_shared_id, owner_id="u2", name="Shared UUID"),
                Project(id=p_other_id, owner_id="u2", name="Other UUID"),
                Note(id="note-1", body="Shared note"),
                Note(id="note-2", body="Unshared note"),
                Document(user_id=1, title="User 1 Doc"),
            ]
        )
        await session.flush()

    await grant(("sample_projects", p_shared_id), "u1", "viewer")
    await grant(("sample_notes", "note-1"), ("team", "t1"), "viewer")

    # UUID PK with custom owner_column="owner_id"
    async with db.session(read_only=True) as session:
        stmt = where_accessible(
            sa.select(Project).order_by(Project.name),
            Project,
            "u1",
            owner_column="owner_id",
        )
        names = [p.name for p in (await session.execute(stmt)).scalars().all()]
    assert names == ["Owned UUID", "Shared UUID"]

    # Model without owner column (owner_column=None)
    async with db.session(read_only=True) as session:
        stmt = where_accessible(
            sa.select(Note),
            Note,
            ("team", "t1"),
            owner_column=None,
        )
        note_ids = [n.id for n in (await session.execute(stmt)).scalars().all()]
    assert note_ids == ["note-1"]

    # Missing owner column raises ValueError
    with pytest.raises(ValueError, match="has no column 'user_id'"):
        where_accessible(sa.select(Note), Note, "u1")

    # Non-user subject ("team", "1") must NOT match Document.user_id == 1!
    async with db.session(read_only=True) as session:
        stmt = where_accessible(sa.select(Document), Document, ("team", "1"))
        docs = list((await session.execute(stmt)).scalars().all())
    assert docs == []
