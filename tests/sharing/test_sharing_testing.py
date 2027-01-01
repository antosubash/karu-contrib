"""Tests for SharingFake, fake_sharing(), and contract_sharing()."""

from __future__ import annotations

from datetime import timedelta

import pytest
from karu.dates import now
from karu.testing import TestClient
from sharing.conftest import SampleUser

from karu_contrib.sharing import (
    ShareManager,
    can_access_shared,
    grant,
    has_access,
    revoke,
    share_manager,
)
from karu_contrib.sharing.testing import contract_sharing, fake_sharing


async def test_contract_sharing_on_real_database(client: TestClient) -> None:
    await contract_sharing(share_manager())


async def test_contract_sharing_on_fake(client: TestClient) -> None:
    with fake_sharing(client):
        await contract_sharing(share_manager())


async def test_sharing_fake_assertions_expiry_and_isolation(
    hierarchical_client: TestClient,
) -> None:
    alice = SampleUser(id=1)
    bob = SampleUser(id=2)
    doc = ("document", 42)

    # Real DB share created before entering fake
    await grant(doc, bob, "viewer")

    fake = fake_sharing(hierarchical_client)
    with pytest.raises(RuntimeError, match="never entered"):
        _ = fake.shares

    with fake:
        # Fake starts empty and does not touch real DB shares
        fake.assert_share_count(0)
        fake.assert_not_shared(doc, bob)

        await grant(doc, alice, "editor", expires_at=now() + timedelta(minutes=10))
        fake.assert_shared(doc, alice)
        fake.assert_shared(doc, alice, role="editor")
        fake.assert_shared(doc, alice, role="viewer")
        fake.assert_share_count(1, resource=doc)
        assert len(fake.shares) == 1

        # can_access_shared works seamlessly through the fake
        assert await can_access_shared(alice, doc, role="viewer")

        with pytest.raises(AssertionError, match="satisfy"):
            fake.assert_shared(doc, alice, role="owner")

        with pytest.raises(AssertionError, match="Expected no active share"):
            fake.assert_not_shared(doc, alice)

        # Controllable clock expires fake shares too
        hierarchical_client.travel(timedelta(minutes=11))
        fake.assert_not_shared(doc, alice)
        fake.assert_share_count(0, resource=doc, include_expired=False)
        fake.assert_share_count(1, resource=doc, include_expired=True)

        await revoke(doc, alice)
        fake.assert_share_count(0, include_expired=True)

    # Exiting fake restores the real database backend
    assert await has_access(doc, bob, role="viewer")
    assert not await has_access(doc, alice)
    assert isinstance(hierarchical_client.app.services_of(ShareManager), ShareManager)
