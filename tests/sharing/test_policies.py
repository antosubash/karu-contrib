"""Tests for the can_access_shared policy helper."""

from __future__ import annotations

from datetime import timedelta

from karu import db
from karu.auth import Ability, allows
from karu.dates import now
from karu.testing import TestClient
from sharing.conftest import Document, SampleUser

from karu_contrib.sharing import can_access_shared, grant


async def test_can_access_shared_owner_shared_expired_and_guest(
    hierarchical_client: TestClient,
) -> None:
    owner = SampleUser(id=1)
    editor = SampleUser(id=2)
    viewer = SampleUser(id=3)
    stranger = SampleUser(id=4)

    async with db.session() as session:
        doc = Document(user_id=owner.id, title="Policy Doc")
        session.add(doc)
        await session.flush()

    await grant(doc, editor, "editor")
    await grant(doc, viewer, "viewer", expires_at=now() + timedelta(minutes=5))

    # Owner always has access (even when role="owner" or role="editor" is required)
    assert await can_access_shared(owner, doc)
    assert await can_access_shared(owner, doc, role="owner")
    assert await can_access_shared(owner, doc, role="editor")

    # Editor satisfies editor and viewer via hierarchy, not owner
    assert await can_access_shared(editor, doc)
    assert await can_access_shared(editor, doc, role="editor")
    assert await can_access_shared(editor, doc, role="viewer")
    assert not await can_access_shared(editor, doc, role="owner")

    # Viewer satisfies viewer before expiry
    assert await can_access_shared(viewer, doc, role="viewer")
    assert not await can_access_shared(viewer, doc, role="editor")

    # Stranger and guest denied
    assert not await can_access_shared(stranger, doc)
    assert not await can_access_shared(None, doc)

    # Works directly with Karu's Ability / allows()
    view_doc = Ability(lambda u, r: can_access_shared(u, r, role="viewer"))
    assert await allows(view_doc, doc, user=owner)
    assert await allows(view_doc, doc, user=editor)
    assert await allows(view_doc, doc, user=viewer)
    assert not await allows(view_doc, doc, user=stranger)
    assert not await allows(view_doc, doc, user=None)

    # After expiry, viewer loses access
    hierarchical_client.travel(timedelta(minutes=6))
    assert not await can_access_shared(viewer, doc)
    assert not await allows(view_doc, doc, user=viewer)


async def test_can_access_shared_with_owner_attr_disabled(client: TestClient) -> None:
    owner = SampleUser(id=1)

    async with db.session() as session:
        doc = Document(user_id=owner.id, title="No Owner Shortcut")
        session.add(doc)
        await session.flush()

    assert await can_access_shared(owner, doc)
    assert not await can_access_shared(owner, doc, owner_attr=None)


async def test_can_access_shared_custom_owner_attr_for_non_user_subject(
    client: TestClient,
) -> None:
    from dataclasses import dataclass

    @dataclass
    class TeamResource:
        id: int
        team_id: str
        user_id: int = 1

    res = TeamResource(id=7, team_id="team-alpha")
    # Non-user subject matches explicit custom owner_attr="team_id"
    assert await can_access_shared(("team", "team-alpha"), res, owner_attr="team_id")
    assert not await can_access_shared(("team", "team-beta"), res, owner_attr="team_id")
    # Non-user subject must NOT match default owner_attr="user_id"
    assert not await can_access_shared(("team", "1"), res)
