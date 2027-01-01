"""ShareManager service, role hierarchy resolution, and top-level helpers."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, datetime
from typing import Protocol

import karu
import sqlalchemy as sa
from karu import db
from karu.dates import now

from karu_contrib.sharing.models import (
    TABLE_NAME,
    ActorLike,
    ResourceLike,
    ResourceRef,
    ResourceShare,
    SubjectLike,
    SubjectRef,
    resolve_actor,
    resolve_resource,
    resolve_resource_type,
    resolve_subject,
)

__all__ = [
    "ShareBackend",
    "ShareManager",
    "get_share",
    "grant",
    "has_access",
    "list_shared_ids",
    "list_shares",
    "normalize_moment",
    "normalize_role_filter",
    "prune_expired",
    "revoke",
    "revoke_all",
    "share_manager",
]


def _require_role_name(role: str, label: str = "role") -> str:
    if not isinstance(role, str) or not role.strip():
        raise ValueError(f"{label} must be a non-empty string, got {role!r}.")
    return role


def normalize_moment(moment: datetime | None, *, label: str = "datetime") -> datetime:
    """Return a UTC-aware ``datetime``, defaulting to ``karu.dates.now()``."""
    if moment is None:
        return now()
    if moment.tzinfo is None:
        raise ValueError(
            f"{label} {moment!r} must be timezone-aware. Use karu.dates.now() or set tzinfo."
        )
    return moment.astimezone(UTC)


def normalize_role_filter(
    role: str | None,
    roles: Collection[str] | None,
) -> frozenset[str] | None:
    """Validate and normalize ``role`` / ``roles`` keyword arguments."""
    if role is not None and roles is not None:
        raise ValueError("Pass either 'role' or 'roles', not both.")
    if role is not None:
        return frozenset({_require_role_name(role)})
    if roles is not None:
        if isinstance(roles, str):
            raise TypeError(
                "Pass 'roles' as a collection of role names, not a bare string; "
                "use role=... for a single role."
            )
        return frozenset(_require_role_name(item, "roles item") for item in roles)
    return None


def _build_role_implications(
    roles: Mapping[str, Sequence[str]] | None,
) -> dict[str, frozenset[str]]:
    """Compute the transitive closure of implied roles for each configured role."""
    if roles is None:
        return {}
    if not isinstance(roles, Mapping):
        raise TypeError(f"roles must be a mapping of role -> implied roles, got {type(roles)}.")
    direct: dict[str, tuple[str, ...]] = {}
    for role_name, implied in roles.items():
        clean_role = _require_role_name(role_name, "role")
        if isinstance(implied, str) or not isinstance(implied, Sequence):
            raise TypeError(
                f"Implied roles for {clean_role!r} must be a sequence of role names, "
                f"not {type(implied).__name__}."
            )
        direct[clean_role] = tuple(_require_role_name(item, "implied role") for item in implied)

    closure: dict[str, frozenset[str]] = {}
    for start in direct:
        visited: set[str] = {start}
        stack = list(direct[start])
        while stack:
            current = stack.pop()
            if current in visited:
                continue
            visited.add(current)
            stack.extend(direct.get(current, ()))
        closure[start] = frozenset(visited)
    return closure


class ShareBackend(Protocol):
    """Storage backend protocol used by :class:`ShareManager` and :class:`SharingFake`."""

    async def grant(
        self,
        resource: ResourceRef,
        subject: SubjectRef,
        role: str,
        *,
        granted_by: str | None,
        expires_at: datetime | None,
        moment: datetime,
    ) -> ResourceShare: ...

    async def revoke(self, resource: ResourceRef, subject: SubjectRef) -> bool: ...

    async def revoke_all(self, resource: ResourceRef) -> int: ...

    async def prune_expired(self, *, moment: datetime) -> int: ...

    async def get_share(
        self,
        resource: ResourceRef,
        subject: SubjectRef,
        *,
        moment: datetime,
    ) -> ResourceShare | None: ...

    async def list_shares(
        self,
        resource: ResourceRef,
        *,
        include_expired: bool,
        moment: datetime,
    ) -> list[ResourceShare]: ...

    async def list_shared_ids(
        self,
        resource_type: str,
        subject: SubjectRef,
        *,
        satisfying_roles: frozenset[str] | None,
        moment: datetime,
    ) -> list[str]: ...


class _DbShareBackend:
    """SQLite- and PostgreSQL-compatible database backend for :class:`ShareManager`."""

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
        row = {
            "resource_type": resource.resource_type,
            "resource_id": resource.resource_id,
            "subject_type": subject.subject_type,
            "subject_id": subject.subject_id,
            "role": role,
            "granted_by": granted_by,
            "expires_at": expires_at,
            "created_at": moment,
            "updated_at": moment,
        }
        await db.table(TABLE_NAME).upsert(
            [row],
            ("resource_type", "resource_id", "subject_type", "subject_id"),
            ("role", "granted_by", "expires_at", "updated_at"),
            idempotent=True,
        )
        with db.writer():
            async with db.session(read_only=True) as session:
                stmt = sa.select(ResourceShare).where(
                    ResourceShare.resource_type == resource.resource_type,
                    ResourceShare.resource_id == resource.resource_id,
                    ResourceShare.subject_type == subject.subject_type,
                    ResourceShare.subject_id == subject.subject_id,
                )
                share = (await session.execute(stmt)).scalar_one()
                session.expunge(share)
                return share

    async def revoke(self, resource: ResourceRef, subject: SubjectRef) -> bool:
        deleted = (
            await db.table(TABLE_NAME)
            .where("resource_type", resource.resource_type)
            .where("resource_id", resource.resource_id)
            .where("subject_type", subject.subject_type)
            .where("subject_id", subject.subject_id)
            .delete()
        )
        return bool(deleted)

    async def revoke_all(self, resource: ResourceRef) -> int:
        deleted = (
            await db.table(TABLE_NAME)
            .where("resource_type", resource.resource_type)
            .where("resource_id", resource.resource_id)
            .delete()
        )
        return int(deleted)

    async def prune_expired(self, *, moment: datetime) -> int:
        async with db.session() as session:
            stmt = sa.delete(ResourceShare).where(
                ResourceShare.expires_at.is_not(None),
                ResourceShare.expires_at <= moment,
            )
            result = await session.execute(stmt)
            return int(getattr(result, "rowcount", 0) or 0)

    async def get_share(
        self,
        resource: ResourceRef,
        subject: SubjectRef,
        *,
        moment: datetime,
    ) -> ResourceShare | None:
        with db.writer():
            async with db.session(read_only=True) as session:
                stmt = sa.select(ResourceShare).where(
                    ResourceShare.resource_type == resource.resource_type,
                    ResourceShare.resource_id == resource.resource_id,
                    ResourceShare.subject_type == subject.subject_type,
                    ResourceShare.subject_id == subject.subject_id,
                    sa.or_(
                        ResourceShare.expires_at.is_(None),
                        ResourceShare.expires_at > moment,
                    ),
                )
                share = (await session.execute(stmt)).scalar_one_or_none()
                if share is not None:
                    session.expunge(share)
                return share

    async def list_shares(
        self,
        resource: ResourceRef,
        *,
        include_expired: bool,
        moment: datetime,
    ) -> list[ResourceShare]:
        with db.writer():
            async with db.session(read_only=True) as session:
                stmt = (
                    sa.select(ResourceShare)
                    .where(
                        ResourceShare.resource_type == resource.resource_type,
                        ResourceShare.resource_id == resource.resource_id,
                    )
                    .order_by(ResourceShare.id.asc())
                )
                if not include_expired:
                    stmt = stmt.where(
                        sa.or_(
                            ResourceShare.expires_at.is_(None),
                            ResourceShare.expires_at > moment,
                        )
                    )
                shares = list((await session.execute(stmt)).scalars().all())
                for share in shares:
                    session.expunge(share)
                return shares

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
        with db.writer():
            async with db.session(read_only=True) as session:
                stmt = (
                    sa.select(ResourceShare.resource_id)
                    .where(
                        ResourceShare.resource_type == resource_type,
                        ResourceShare.subject_type == subject.subject_type,
                        ResourceShare.subject_id == subject.subject_id,
                        sa.or_(
                            ResourceShare.expires_at.is_(None),
                            ResourceShare.expires_at > moment,
                        ),
                    )
                    .order_by(ResourceShare.id.asc())
                )
                if satisfying_roles is not None:
                    stmt = stmt.where(ResourceShare.role.in_(sorted(satisfying_roles)))
                return list((await session.execute(stmt)).scalars().all())


class ShareManager:
    """Service managing row-level resource shares and optional role hierarchies."""

    def __init__(self, *, roles: Mapping[str, Sequence[str]] | None = None) -> None:
        self._implications = _build_role_implications(roles)
        self._backend: ShareBackend = _DbShareBackend()

    @property
    def backend(self) -> ShareBackend:
        """Current storage backend (database by default, swappable by ``SharingFake``)."""
        return self._backend

    def set_backend(self, backend: ShareBackend) -> None:
        """Replace the storage backend (used by ``SharingFake``)."""
        self._backend = backend

    def satisfying_roles(self, required: Collection[str]) -> frozenset[str]:
        """Return all stored share roles that satisfy any role in ``required``."""
        req = frozenset(required)
        if not req:
            return frozenset()
        matches = set(req)
        for role_name, implied in self._implications.items():
            if implied & req:
                matches.add(role_name)
        return frozenset(matches)

    def role_satisfies(self, granted_role: str, required: frozenset[str]) -> bool:
        """Return whether ``granted_role`` satisfies at least one role in ``required``."""
        if not required:
            return False
        implied = self._implications.get(granted_role, frozenset({granted_role}))
        return bool(implied & required)

    async def grant(
        self,
        resource: ResourceLike,
        subject: SubjectLike,
        role: str,
        *,
        granted_by: ActorLike | None = None,
        expires_at: datetime | None = None,
    ) -> ResourceShare:
        """Grant or update a share for ``subject`` on ``resource`` (idempotent upsert)."""
        res_ref = resolve_resource(resource)
        subj_ref = resolve_subject(subject)
        clean_role = _require_role_name(role)
        actor = resolve_actor(granted_by)
        normalized_expiry = (
            normalize_moment(expires_at, label="expires_at") if expires_at is not None else None
        )
        return await self._backend.grant(
            res_ref,
            subj_ref,
            clean_role,
            granted_by=actor,
            expires_at=normalized_expiry,
            moment=now(),
        )

    async def revoke(self, resource: ResourceLike, subject: SubjectLike) -> bool:
        """Revoke the share for ``subject`` on ``resource``; return whether one existed."""
        return await self._backend.revoke(resolve_resource(resource), resolve_subject(subject))

    async def revoke_all(self, resource: ResourceLike) -> int:
        """Revoke all shares for ``resource`` and return the number of deleted rows."""
        return await self._backend.revoke_all(resolve_resource(resource))

    async def prune_expired(self) -> int:
        """Delete all shares where ``expires_at <= now()`` and return the deleted count."""
        return await self._backend.prune_expired(moment=now())

    async def get_share(
        self,
        resource: ResourceLike,
        subject: SubjectLike,
    ) -> ResourceShare | None:
        """Return the active share for ``subject`` on ``resource``, or ``None``."""
        return await self._backend.get_share(
            resolve_resource(resource),
            resolve_subject(subject),
            moment=now(),
        )

    async def has_access(
        self,
        resource: ResourceLike,
        subject: SubjectLike,
        *,
        role: str | None = None,
        roles: Collection[str] | None = None,
    ) -> bool:
        """Return whether ``subject`` holds an active share on ``resource`` satisfying the role."""
        required = normalize_role_filter(role, roles)
        share = await self.get_share(resource, subject)
        if share is None:
            return False
        if required is None:
            return True
        return self.role_satisfies(share.role, required)

    async def list_shares(
        self,
        resource: ResourceLike,
        *,
        include_expired: bool = False,
    ) -> list[ResourceShare]:
        """List shares for ``resource``, excluding expired shares by default."""
        return await self._backend.list_shares(
            resolve_resource(resource),
            include_expired=include_expired,
            moment=now(),
        )

    async def list_shared_ids(
        self,
        resource_type: str | type[object],
        subject: SubjectLike,
        *,
        role: str | None = None,
        roles: Collection[str] | None = None,
    ) -> list[str]:
        """List resource IDs of ``resource_type`` actively shared with ``subject``."""
        required = normalize_role_filter(role, roles)
        satisfying = self.satisfying_roles(required) if required is not None else None
        return await self._backend.list_shared_ids(
            resolve_resource_type(resource_type),
            resolve_subject(subject),
            satisfying_roles=satisfying,
            moment=now(),
        )


def share_manager() -> ShareManager:
    """Return the active app's :class:`ShareManager`."""
    try:
        return karu.services_of(ShareManager)
    except LookupError as exc:
        raise LookupError(
            "SharingPackage is not registered on this app. "
            "Add SharingPackage() to Options(packages=(...))."
        ) from exc


async def grant(
    resource: ResourceLike,
    subject: SubjectLike,
    role: str,
    *,
    granted_by: ActorLike | None = None,
    expires_at: datetime | None = None,
) -> ResourceShare:
    """Grant or update a share on the active app's :class:`ShareManager`."""
    return await share_manager().grant(
        resource,
        subject,
        role,
        granted_by=granted_by,
        expires_at=expires_at,
    )


async def revoke(resource: ResourceLike, subject: SubjectLike) -> bool:
    """Revoke a share on the active app's :class:`ShareManager`."""
    return await share_manager().revoke(resource, subject)


async def revoke_all(resource: ResourceLike) -> int:
    """Revoke all shares for a resource on the active app's :class:`ShareManager`."""
    return await share_manager().revoke_all(resource)


async def prune_expired() -> int:
    """Delete expired shares on the active app's :class:`ShareManager`."""
    return await share_manager().prune_expired()


async def get_share(resource: ResourceLike, subject: SubjectLike) -> ResourceShare | None:
    """Fetch an active share on the active app's :class:`ShareManager`."""
    return await share_manager().get_share(resource, subject)


async def has_access(
    resource: ResourceLike,
    subject: SubjectLike,
    *,
    role: str | None = None,
    roles: Collection[str] | None = None,
) -> bool:
    """Check whether ``subject`` has an active share on ``resource``."""
    return await share_manager().has_access(resource, subject, role=role, roles=roles)


async def list_shares(
    resource: ResourceLike,
    *,
    include_expired: bool = False,
) -> list[ResourceShare]:
    """List shares for ``resource`` on the active app's :class:`ShareManager`."""
    return await share_manager().list_shares(resource, include_expired=include_expired)


async def list_shared_ids(
    resource_type: str | type[object],
    subject: SubjectLike,
    *,
    role: str | None = None,
    roles: Collection[str] | None = None,
) -> list[str]:
    """List resource IDs actively shared with ``subject``."""
    return await share_manager().list_shared_ids(resource_type, subject, role=role, roles=roles)
