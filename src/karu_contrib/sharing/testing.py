"""Instance-scoped SharingFake and reusable contract tests for ``karu_contrib.sharing``."""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime, timedelta
from typing import Any

from karu.dates import now
from karu.testing import Fake, track

from karu_contrib.sharing.manager import (
    ShareBackend,
    ShareManager,
    normalize_role_filter,
)
from karu_contrib.sharing.models import (
    ResourceLike,
    ResourceRef,
    ResourceShare,
    SubjectLike,
    SubjectRef,
    resolve_resource,
    resolve_subject,
)

__all__ = ["SharingFake", "contract_sharing", "fake_sharing"]

type _ShareKey = tuple[str, str, str, str]


def _make_share(
    *,
    share_id: int,
    resource: ResourceRef,
    subject: SubjectRef,
    role: str,
    granted_by: str | None,
    expires_at: datetime | None,
    created_at: datetime,
    updated_at: datetime,
) -> ResourceShare:
    share = ResourceShare(
        resource_type=resource.resource_type,
        resource_id=resource.resource_id,
        subject_type=subject.subject_type,
        subject_id=subject.subject_id,
        role=role,
        granted_by=granted_by,
        expires_at=expires_at,
    )
    share.id = share_id
    share.created_at = created_at
    share.updated_at = updated_at
    return share


def _clone_share(share: ResourceShare) -> ResourceShare:
    return _make_share(
        share_id=share.id,
        resource=ResourceRef(share.resource_type, share.resource_id),
        subject=SubjectRef(share.subject_type, share.subject_id),
        role=share.role,
        granted_by=share.granted_by,
        expires_at=share.expires_at,
        created_at=share.created_at,
        updated_at=share.updated_at,
    )


class _MemoryShareBackend:
    """In-memory :class:`ShareBackend` used by :class:`SharingFake`."""

    def __init__(self) -> None:
        self._next_id = 1
        self._rows: dict[_ShareKey, ResourceShare] = {}

    def all_shares(self) -> list[ResourceShare]:
        return [_clone_share(s) for s in self._rows.values()]

    async def grant(
        self,
        resource: ResourceRef,
        subject: SubjectRef,
        role: str,
        *,
        granted_by: str | None,
        expires_at: datetime | None,
        moment: datetime,
    ) -> ResourceShare:
        key: _ShareKey = (
            resource.resource_type,
            resource.resource_id,
            subject.subject_type,
            subject.subject_id,
        )
        existing = self._rows.get(key)
        if existing is not None:
            updated = _make_share(
                share_id=existing.id,
                resource=resource,
                subject=subject,
                role=role,
                granted_by=granted_by,
                expires_at=expires_at,
                created_at=existing.created_at,
                updated_at=moment,
            )
            self._rows[key] = updated
            return _clone_share(updated)

        share = _make_share(
            share_id=self._next_id,
            resource=resource,
            subject=subject,
            role=role,
            granted_by=granted_by,
            expires_at=expires_at,
            created_at=moment,
            updated_at=moment,
        )
        self._next_id += 1
        self._rows[key] = share
        return _clone_share(share)

    async def revoke(self, resource: ResourceRef, subject: SubjectRef) -> bool:
        key: _ShareKey = (
            resource.resource_type,
            resource.resource_id,
            subject.subject_type,
            subject.subject_id,
        )
        return self._rows.pop(key, None) is not None

    async def revoke_all(self, resource: ResourceRef) -> int:
        keys = [
            key
            for key in self._rows
            if key[0] == resource.resource_type and key[1] == resource.resource_id
        ]
        for key in keys:
            del self._rows[key]
        return len(keys)

    async def prune_expired(self, *, moment: datetime) -> int:
        keys = [
            key
            for key, share in self._rows.items()
            if share.expires_at is not None and share.expires_at <= moment
        ]
        for key in keys:
            del self._rows[key]
        return len(keys)

    async def get_share(
        self,
        resource: ResourceRef,
        subject: SubjectRef,
        *,
        moment: datetime,
    ) -> ResourceShare | None:
        key: _ShareKey = (
            resource.resource_type,
            resource.resource_id,
            subject.subject_type,
            subject.subject_id,
        )
        share = self._rows.get(key)
        if share is None or share.is_expired(at=moment):
            return None
        return _clone_share(share)

    async def list_shares(
        self,
        resource: ResourceRef,
        *,
        include_expired: bool,
        moment: datetime,
    ) -> list[ResourceShare]:
        results = [
            _clone_share(share)
            for share in self._rows.values()
            if share.resource_type == resource.resource_type
            and share.resource_id == resource.resource_id
            and (include_expired or not share.is_expired(at=moment))
        ]
        results.sort(key=lambda s: s.id)
        return results

    async def list_shared_ids(
        self,
        resource_type: str,
        subject: SubjectRef,
        *,
        satisfying_roles: frozenset[str] | None,
        moment: datetime,
    ) -> list[str]:
        if satisfying_roles is not None and not satisfying_roles:
            return []
        matches = [
            share
            for share in self._rows.values()
            if share.resource_type == resource_type
            and share.subject_type == subject.subject_type
            and share.subject_id == subject.subject_id
            and not share.is_expired(at=moment)
            and (satisfying_roles is None or share.role in satisfying_roles)
        ]
        matches.sort(key=lambda s: s.id)
        return [share.resource_id for share in matches]


class SharingFake(Fake):
    """Swap a :class:`ShareManager`'s backend with an isolated in-memory store for tests."""

    reads = ("shares",)

    def __init__(self, manager: ShareManager) -> None:
        self._manager = manager
        self._memory = _MemoryShareBackend()
        self._previous: list[ShareBackend] = []

    @property
    def shares(self) -> list[ResourceShare]:
        """Snapshot of all shares currently stored in the fake."""
        return self._memory.all_shares()

    def _install(self) -> None:
        self._previous.append(self._manager.backend)
        self._manager.set_backend(self._memory)

    def _uninstall(self) -> None:
        if self._previous:
            self._manager.set_backend(self._previous.pop())

    def assert_shared(
        self,
        resource: ResourceLike,
        subject: SubjectLike,
        *,
        role: str | None = None,
        roles: Collection[str] | None = None,
    ) -> None:
        """Assert ``subject`` has an active share on ``resource`` matching ``role``/``roles``."""
        res_ref = resolve_resource(resource)
        subj_ref = resolve_subject(subject)
        required = normalize_role_filter(role, roles)
        moment = now()
        key: _ShareKey = (
            res_ref.resource_type,
            res_ref.resource_id,
            subj_ref.subject_type,
            subj_ref.subject_id,
        )
        share = self._memory._rows.get(key)
        if share is None or share.is_expired(at=moment):
            raise AssertionError(
                f"Expected an active share for {subj_ref} on {res_ref}, but none was found."
            )
        if required is not None and not self._manager.role_satisfies(share.role, required):
            raise AssertionError(
                f"Expected share for {subj_ref} on {res_ref} to satisfy {sorted(required)}, "
                f"but found role {share.role!r}."
            )

    def assert_not_shared(self, resource: ResourceLike, subject: SubjectLike) -> None:
        """Assert that ``subject`` has no active share on ``resource``."""
        res_ref = resolve_resource(resource)
        subj_ref = resolve_subject(subject)
        moment = now()
        key: _ShareKey = (
            res_ref.resource_type,
            res_ref.resource_id,
            subj_ref.subject_type,
            subj_ref.subject_id,
        )
        share = self._memory._rows.get(key)
        if share is not None and not share.is_expired(at=moment):
            raise AssertionError(
                f"Expected no active share for {subj_ref} on {res_ref}, "
                f"but found role {share.role!r}."
            )

    def assert_share_count(
        self,
        expected: int,
        *,
        resource: ResourceLike | None = None,
        include_expired: bool = False,
    ) -> None:
        """Assert the total number of shares (optionally scoped to one ``resource``)."""
        moment = now()
        res_ref = resolve_resource(resource) if resource is not None else None
        matches = [
            share
            for share in self._memory._rows.values()
            if (include_expired or not share.is_expired(at=moment))
            and (
                res_ref is None
                or (
                    share.resource_type == res_ref.resource_type
                    and share.resource_id == res_ref.resource_id
                )
            )
        ]
        if len(matches) != expected:
            scope = f" for {res_ref}" if res_ref is not None else ""
            raise AssertionError(f"Expected {expected} share(s){scope}, found {len(matches)}.")


def fake_sharing(app_or_client: Any) -> SharingFake:
    """Create a tracked :class:`SharingFake` for an ``App`` or ``TestClient``."""
    app = getattr(app_or_client, "app", app_or_client)
    manager = app.services_of(ShareManager)
    fake = SharingFake(manager)
    return track(app_or_client, fake, "fake_sharing")


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


async def contract_sharing(manager: ShareManager) -> None:
    """Verify that a :class:`ShareManager` (real or fake) obeys the sharing contract."""
    doc_a = ("contract_doc", "a")
    doc_b = ("contract_doc", "b")
    alice = ("user", "contract-alice")
    bob = ("user", "contract-bob")
    team = ("team", "contract-team")

    # 1. Grant and read back
    created = await manager.grant(doc_a, alice, "viewer", granted_by="owner-1")
    _check(created.resource_type == "contract_doc", f"unexpected resource_type: {created}")
    _check(created.resource_id == "a", f"unexpected resource_id: {created}")
    _check(created.subject_type == "user", f"unexpected subject_type: {created}")
    _check(created.subject_id == "contract-alice", f"unexpected subject_id: {created}")
    _check(created.role == "viewer", f"unexpected role: {created}")
    _check(created.granted_by == "owner-1", f"unexpected granted_by: {created}")
    _check(created.expires_at is None, f"expected expires_at=None, got {created.expires_at}")

    fetched = await manager.get_share(doc_a, alice)
    _check(fetched is not None, "expected get_share() to return the created share")
    if fetched is not None:
        _check(fetched.id == created.id, f"expected id {created.id}, got {fetched.id}")
        _check(fetched.role == "viewer", f"expected role 'viewer', got {fetched.role!r}")
    _check(await manager.has_access(doc_a, alice), "expected has_access() to be True")
    _check(
        await manager.has_access(doc_a, alice, role="viewer"),
        "expected has_access(role='viewer') to be True",
    )
    _check(
        not await manager.has_access(doc_a, alice, role="editor"),
        "expected has_access(role='editor') to be False",
    )

    # 2. Idempotent upsert updates role, granted_by, expires_at without duplicating
    future_expiry = now() + timedelta(hours=2)
    updated = await manager.grant(
        doc_a,
        alice,
        "editor",
        granted_by="owner-2",
        expires_at=future_expiry,
    )
    _check(updated.id == created.id, f"upsert should preserve id {created.id}, got {updated.id}")
    _check(updated.role == "editor", f"upsert should update role to 'editor', got {updated.role!r}")
    _check(
        updated.granted_by == "owner-2",
        f"upsert should update granted_by to 'owner-2', got {updated.granted_by!r}",
    )
    _check(
        updated.expires_at == future_expiry,
        f"upsert should update expires_at to {future_expiry}, got {updated.expires_at}",
    )
    _check(
        len(await manager.list_shares(doc_a)) == 1,
        "upsert must not create duplicate rows",
    )

    # 3. Multiple subjects and resources + list_shared_ids
    await manager.grant(doc_a, team, "viewer")
    await manager.grant(doc_b, alice, "viewer")
    _check(len(await manager.list_shares(doc_a)) == 2, "expected 2 shares on doc_a")
    _check(
        set(await manager.list_shared_ids("contract_doc", alice)) == {"a", "b"},
        "expected alice to have shares on 'a' and 'b'",
    )
    _check(
        await manager.list_shared_ids("contract_doc", alice, role="editor") == ["a"],
        "expected alice to have 'editor' share only on 'a'",
    )
    _check(
        await manager.list_shared_ids("contract_doc", team, role="viewer") == ["a"],
        "expected team to have 'viewer' share on 'a'",
    )

    # 4. Expired share exclusion and prune_expired
    past_expiry = now() - timedelta(seconds=1)
    await manager.grant(doc_a, bob, "viewer", expires_at=past_expiry)
    _check(await manager.get_share(doc_a, bob) is None, "expired share must be excluded")
    _check(not await manager.has_access(doc_a, bob), "expired share must not grant access")
    _check(
        await manager.list_shared_ids("contract_doc", bob) == [],
        "expired share must be excluded from list_shared_ids()",
    )
    _check(
        len(await manager.list_shares(doc_a, include_expired=False)) == 2,
        "list_shares(include_expired=False) must exclude expired shares",
    )
    _check(
        len(await manager.list_shares(doc_a, include_expired=True)) == 3,
        "list_shares(include_expired=True) must include expired shares",
    )

    pruned = await manager.prune_expired()
    _check(pruned == 1, f"expected prune_expired() to delete 1 share, got {pruned}")
    _check(
        len(await manager.list_shares(doc_a, include_expired=True)) == 2,
        "expected 2 shares remaining after prune_expired()",
    )

    # 5. Revoke single and revoke_all
    _check(await manager.revoke(doc_b, alice) is True, "expected revoke() to return True")
    _check(await manager.revoke(doc_b, alice) is False, "expected second revoke() to return False")
    _check(await manager.get_share(doc_b, alice) is None, "revoked share must be gone")

    removed = await manager.revoke_all(doc_a)
    _check(removed == 2, f"expected revoke_all() to delete 2 shares, got {removed}")
    _check(await manager.list_shares(doc_a) == [], "expected no shares left after revoke_all()")
