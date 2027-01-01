"""SQLAlchemy query helpers for filtering rows by ownership and active shares."""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime
from typing import Any

import karu
import sqlalchemy as sa

from karu_contrib.sharing.manager import ShareManager, normalize_moment, normalize_role_filter
from karu_contrib.sharing.models import (
    ResourceShare,
    SubjectLike,
    resolve_resource_type,
    resolve_subject,
)

__all__ = ["shared_resource_ids_subquery", "where_accessible"]


def _active_manager() -> ShareManager | None:
    app = karu.current_app()
    if app is None:
        return None
    try:
        return app.services_of(ShareManager)
    except LookupError:
        return None


def shared_resource_ids_subquery(
    resource_type: str | type[Any],
    subject: SubjectLike,
    *,
    role: str | None = None,
    roles: Collection[str] | None = None,
    now_at: datetime | None = None,
) -> sa.Select[Any]:
    """Build a ``SELECT resource_id`` query for rows actively shared with ``subject``.

    Excludes expired shares (``expires_at <= now_at``) and, when ``SharingPackage`` is active on
    the current app, expands ``role`` / ``roles`` using its configured role hierarchy.
    """
    res_type = resolve_resource_type(resource_type)
    subj = resolve_subject(subject)
    moment = normalize_moment(now_at, label="now_at")
    required = normalize_role_filter(role, roles)

    stmt = sa.select(ResourceShare.resource_id).where(
        ResourceShare.resource_type == res_type,
        ResourceShare.subject_type == subj.subject_type,
        ResourceShare.subject_id == subj.subject_id,
        sa.or_(
            ResourceShare.expires_at.is_(None),
            ResourceShare.expires_at > moment,
        ),
    )
    if required is not None:
        manager = _active_manager()
        satisfying = manager.satisfying_roles(required) if manager is not None else required
        if not satisfying:
            stmt = stmt.where(sa.false())
        else:
            stmt = stmt.where(ResourceShare.role.in_(sorted(satisfying)))
    return stmt


def where_accessible[S: sa.Select[Any]](
    stmt: S,
    model: type[Any],
    subject: SubjectLike,
    *,
    owner_column: str | None = "user_id",
    resource_type: str | None = None,
    role: str | None = None,
    roles: Collection[str] | None = None,
    now_at: datetime | None = None,
) -> S:
    """Filter a SQLAlchemy ``select(model)`` to rows owned by or actively shared with ``subject``.

    Works on both SQLite and PostgreSQL for integer, string, ULID, and UUID primary keys by
    casting the model's primary key and owner column to text when comparing against
    ``ResourceShare`` string identifiers.
    """
    mapper = sa.inspect(model)
    pk_cols = mapper.primary_key
    if len(pk_cols) != 1:
        raise ValueError(
            f"{model.__name__} must have a single primary key column to use where_accessible()."
        )
    pk_col = pk_cols[0]
    res_type = (
        resolve_resource_type(resource_type)
        if resource_type is not None
        else resolve_resource_type(model)
    )
    subj = resolve_subject(subject)
    subquery = shared_resource_ids_subquery(
        res_type,
        subj,
        role=role,
        roles=roles,
        now_at=now_at,
    )
    shared_cond = sa.cast(pk_col, sa.String).in_(subquery)

    if owner_column is None:
        return stmt.where(shared_cond)

    if owner_column not in mapper.columns:
        raise ValueError(
            f"{model.__name__} has no column {owner_column!r}; "
            "pass owner_column=None if the model does not have an owner column."
        )
    # Only match the default "user_id" column for user subjects so a team/org ID
    # cannot collide with a user_id. Custom owner columns (e.g. "team_id") always apply.
    if subj.subject_type != "user" and owner_column == "user_id":
        return stmt.where(shared_cond)

    owner_col = mapper.columns[owner_column]
    owner_cond = sa.cast(owner_col, sa.String) == subj.subject_id
    return stmt.where(sa.or_(owner_cond, shared_cond))
