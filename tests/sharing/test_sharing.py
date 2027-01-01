"""Tests for ShareManager lifecycle, upsert, expiry, role hierarchy, and resolution."""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from karu import db
from karu.dates import now
from karu.testing import TestClient
from sharing.conftest import Document, SampleUser, make_options

from karu_contrib.sharing import (
    ResourceRef,
    SharingPackage,
    SubjectRef,
    get_share,
    grant,
    has_access,
    list_shared_ids,
    list_shares,
    prune_expired,
    revoke,
    revoke_all,
)


async def test_grant_upsert_revoke_and_revoke_all(client: TestClient) -> None:
    alice = SampleUser(id=1)
    bob = SampleUser(id=2)
    owner = SampleUser(id=99)

    async with db.session() as session:
        doc = Document(user_id=owner.id, title="Design Doc")
        session.add(doc)
        await session.flush()
        doc_id = doc.id

    share = await grant(doc, alice, "viewer", granted_by=owner)
    assert share.resource_type == "sample_documents"
    assert share.resource_id == str(doc_id)
    assert share.subject_type == "user"
    assert share.subject_id == "1"
    assert share.role == "viewer"
    assert share.granted_by == "99"
    assert share.expires_at is None

    created_at = share.created_at
    client.travel(timedelta(minutes=5))

    # Idempotent upsert updates role, granted_by, expires_at, updated_at while preserving created_at
    expiry = now() + timedelta(hours=1)
    updated = await grant(doc, alice, "editor", granted_by="admin-1", expires_at=expiry)
    assert updated.id == share.id
    assert updated.role == "editor"
    assert updated.granted_by == "admin-1"
    assert updated.expires_at == expiry
    assert updated.created_at == created_at
    assert updated.updated_at > created_at

    # Second subject (team) and third subject (bob)
    await grant(doc, ("team", "eng"), "viewer")
    await grant(doc, bob, "viewer")
    shares = await list_shares(doc)
    assert len(shares) == 3

    # Revoke single
    assert await revoke(doc, bob) is True
    assert await revoke(doc, bob) is False
    assert await get_share(doc, bob) is None
    assert len(await list_shares(doc)) == 2

    # Revoke all on resource leaves other resources untouched
    other = ("sample_documents", 9999)
    await grant(other, alice, "viewer")
    removed = await revoke_all(doc)
    assert removed == 2
    assert await list_shares(doc) == []
    assert await has_access(other, alice, role="viewer")


async def test_expiry_exclusion_with_controllable_clock(client: TestClient) -> None:
    doc = ("document", uuid4())
    alice = SampleUser(id=10)
    bob = SampleUser(id=20)

    await grant(doc, alice, "editor", expires_at=now() + timedelta(minutes=30))
    await grant(doc, bob, "viewer")  # no expiry

    assert await get_share(doc, alice) is not None
    assert await has_access(doc, alice, role="editor")
    assert await list_shared_ids("document", alice) == [str(doc[1])]

    # Travel exactly to expiry boundary (expires_at <= now() is expired)
    client.travel(timedelta(minutes=30))

    assert await get_share(doc, alice) is None
    assert not await has_access(doc, alice)
    assert await list_shared_ids("document", alice) == []
    assert len(await list_shares(doc, include_expired=False)) == 1
    assert len(await list_shares(doc, include_expired=True)) == 2

    # Prune deletes only expired rows
    pruned = await prune_expired()
    assert pruned == 1
    assert len(await list_shares(doc, include_expired=True)) == 1
    assert await has_access(doc, bob, role="viewer")


async def test_role_hierarchy_direct_and_transitive(hierarchical_client: TestClient) -> None:
    doc = ("document", "doc-1")
    alice = "user-alice"
    bob = "user-bob"
    carol = "user-carol"

    await grant(doc, alice, "owner")
    await grant(doc, bob, "editor")
    await grant(doc, carol, "viewer")

    # owner -> editor -> viewer (transitive)
    assert await has_access(doc, alice, role="owner")
    assert await has_access(doc, alice, role="editor")
    assert await has_access(doc, alice, role="viewer")

    # editor -> viewer (not owner)
    assert not await has_access(doc, bob, role="owner")
    assert await has_access(doc, bob, role="editor")
    assert await has_access(doc, bob, role="viewer")

    # viewer only
    assert not await has_access(doc, carol, role="owner")
    assert not await has_access(doc, carol, role="editor")
    assert await has_access(doc, carol, role="viewer")

    # roles= collection and list_shared_ids respect hierarchy
    assert await has_access(doc, bob, roles=("owner", "editor"))
    assert not await has_access(doc, carol, roles=("owner", "editor"))
    assert not await has_access(doc, alice, roles=())
    assert await list_shared_ids("document", alice, role="viewer") == ["doc-1"]
    assert await list_shared_ids("document", bob, role="owner") == []


async def test_cyclic_role_hierarchy_terminates() -> None:
    pkg = SharingPackage(roles={"a": ("b",), "b": ("a",)})
    async with TestClient(make_options(pkg)) as client, client.refresh_database():
        await grant(("doc", 1), "u1", "a")
        assert await has_access(("doc", 1), "u1", role="b")
        assert await has_access(("doc", 1), "u1", role="a")


async def test_refs_and_validation_errors(client: TestClient) -> None:
    ref = ResourceRef("project", "p-1")
    subj = SubjectRef("team", "t-1")
    await grant(ref, subj, "member")
    assert await has_access(ref, subj, role="member")

    # Naive datetime rejected
    with pytest.raises(ValueError, match="timezone-aware"):
        await grant(ref, subj, "member", expires_at=datetime(2028, 1, 1))

    # Passing both role and roles rejected
    with pytest.raises(ValueError, match="not both"):
        await has_access(ref, subj, role="member", roles=("member",))

    # Bare string for roles= rejected
    with pytest.raises(TypeError, match="not a bare string"):
        await has_access(ref, subj, roles="member")

    # Unsaved model (PK is None) rejected
    unsaved = Document(user_id=1, title="Unsaved")
    with pytest.raises(ValueError, match="persist the model"):
        await grant(unsaved, 1, "viewer")

    # Model classes (type objects) rejected instead of treated as instances
    from karu_contrib.sharing.models import resolve_actor, resolve_resource, resolve_subject

    with pytest.raises(TypeError, match="got class 'Document'"):
        resolve_resource(Document)
    with pytest.raises(TypeError, match="got class 'Document'"):
        resolve_subject(Document)
    with pytest.raises(TypeError, match="got class 'Document'"):
        resolve_actor(Document)
    with pytest.raises(TypeError, match="got class 'Document'"):
        await grant(Document, 1, "viewer")

    # Naive datetime rejected in ResourceShare.is_expired(at=...)
    share = await grant(ref, subj, "member")
    with pytest.raises(ValueError, match="timezone-aware"):
        share.is_expired(at=datetime(2028, 1, 1))
