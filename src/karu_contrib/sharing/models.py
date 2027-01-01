"""ORM model and identifier resolution for row-level resource sharing."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from karu import orm
from karu.dates import now
from karu.orm import UtcDateTime
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

TABLE_NAME = "sharing_resource_shares"

__all__ = [
    "TABLE_NAME",
    "ActorLike",
    "Base",
    "ResourceLike",
    "ResourceRef",
    "ResourceShare",
    "SubjectLike",
    "SubjectRef",
    "normalize_moment",
    "resolve_actor",
    "resolve_resource",
    "resolve_resource_type",
    "resolve_subject",
]


@dataclass(frozen=True, slots=True)
class ResourceRef:
    """Normalized ``(resource_type, resource_id)`` pair identifying a shared row."""

    resource_type: str
    resource_id: str


@dataclass(frozen=True, slots=True)
class SubjectRef:
    """Normalized ``(subject_type, subject_id)`` pair identifying a share recipient."""

    subject_type: str
    subject_id: str


type ResourceLike = ResourceRef | tuple[str, Any] | Any
type SubjectLike = SubjectRef | tuple[str, Any] | int | str | UUID | Any
type ActorLike = int | str | UUID | Any


def normalize_moment(moment: datetime | None, *, label: str = "datetime") -> datetime:
    """Return a UTC-aware ``datetime``, defaulting to ``karu.dates.now()``."""
    if moment is None:
        return now()
    if moment.tzinfo is None:
        raise ValueError(
            f"{label} {moment!r} must be timezone-aware. Use karu.dates.now() or set tzinfo."
        )
    return moment.astimezone(UTC)


def _require_non_empty(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string, got {value!r}.")
    return value


def _stringify_id(value: Any, label: str) -> str:
    if value is None or isinstance(value, bool):
        raise ValueError(f"{label} cannot be {value!r}.")
    text = str(value)
    if not text.strip():
        raise ValueError(f"{label} must be non-empty, got {value!r}.")
    return text


def resolve_resource_type(resource_type: str | type[Any]) -> str:
    """Return the canonical resource type string for a string or SQLAlchemy model class."""
    if isinstance(resource_type, str):
        return _require_non_empty(resource_type, "resource_type")
    if isinstance(resource_type, type):
        tablename = getattr(resource_type, "__tablename__", None)
        if isinstance(tablename, str) and tablename.strip():
            return tablename
        return _require_non_empty(resource_type.__name__.lower(), "resource_type")
    raise TypeError(
        f"Expected a resource type name or model class, got {type(resource_type).__name__}."
    )


def resolve_resource(resource: ResourceLike) -> ResourceRef:
    """Normalize a model instance, ``(type, id)`` tuple, or ``ResourceRef``."""
    if isinstance(resource, type):
        raise TypeError(
            "Expected a resource instance or (resource_type, resource_id) tuple, "
            f"got class {resource.__name__!r}."
        )
    if isinstance(resource, ResourceRef):
        return ResourceRef(
            resource_type=_require_non_empty(resource.resource_type, "resource_type"),
            resource_id=_stringify_id(resource.resource_id, "resource_id"),
        )
    if isinstance(resource, tuple):
        if len(resource) != 2:
            raise ValueError(
                f"Resource tuple must be (resource_type, resource_id), got length {len(resource)}."
            )
        return ResourceRef(
            resource_type=_require_non_empty(resource[0], "resource_type"),
            resource_id=_stringify_id(resource[1], "resource_id"),
        )
    # SQLAlchemy ORM model instance
    mapper = sa.inspect(type(resource), raiseerr=False)
    if mapper is not None and hasattr(mapper, "primary_key"):
        pk_cols = mapper.primary_key
        if len(pk_cols) != 1:
            raise ValueError(
                f"{type(resource).__name__} has a composite primary key; "
                "pass an explicit (resource_type, resource_id) tuple instead."
            )
        pk_attr = mapper.get_property_by_column(pk_cols[0]).key
        pk_val = getattr(resource, pk_attr, None)
        if pk_val is None:
            raise ValueError(
                f"{type(resource).__name__}.{pk_attr} is None; persist the model before sharing it."
            )
        return ResourceRef(
            resource_type=resolve_resource_type(type(resource)),
            resource_id=_stringify_id(pk_val, "resource_id"),
        )
    # Plain object with id / resource_id
    res_id = getattr(resource, "resource_id", None)
    if res_id is None:
        res_id = getattr(resource, "id", None)
    if res_id is None:
        raise TypeError(
            f"Cannot resolve resource from {type(resource).__name__}; pass a model instance, "
            "an object with an 'id' attribute, or a (resource_type, resource_id) tuple."
        )
    explicit_type = getattr(resource, "resource_type", None)
    res_type = (
        _require_non_empty(explicit_type, "resource_type")
        if explicit_type is not None
        else resolve_resource_type(type(resource))
    )
    return ResourceRef(
        resource_type=res_type,
        resource_id=_stringify_id(res_id, "resource_id"),
    )


def resolve_subject(subject: SubjectLike) -> SubjectRef:
    """Normalize a user object, ID, ``(subject_type, subject_id)`` tuple, or ``SubjectRef``."""
    if isinstance(subject, type):
        raise TypeError(
            "Expected a subject instance, ID, or (subject_type, subject_id) tuple, "
            f"got class {subject.__name__!r}."
        )
    if isinstance(subject, SubjectRef):
        return SubjectRef(
            subject_type=_require_non_empty(subject.subject_type, "subject_type"),
            subject_id=_stringify_id(subject.subject_id, "subject_id"),
        )
    if isinstance(subject, tuple):
        if len(subject) != 2:
            raise ValueError(
                f"Subject tuple must be (subject_type, subject_id), got length {len(subject)}."
            )
        return SubjectRef(
            subject_type=_require_non_empty(subject[0], "subject_type"),
            subject_id=_stringify_id(subject[1], "subject_id"),
        )
    if isinstance(subject, (int, str, UUID)) and not isinstance(subject, bool):
        return SubjectRef(
            subject_type="user",
            subject_id=_stringify_id(subject, "subject_id"),
        )
    subj_type = getattr(subject, "subject_type", "user")
    for method_name in ("auth_id", "get_auth_identifier"):
        method = getattr(subject, method_name, None)
        if callable(method):
            return SubjectRef(
                subject_type=_require_non_empty(subj_type, "subject_type"),
                subject_id=_stringify_id(method(), "subject_id"),
            )
    subj_id = getattr(subject, "id", None)
    if subj_id is not None:
        return SubjectRef(
            subject_type=_require_non_empty(subj_type, "subject_type"),
            subject_id=_stringify_id(subj_id, "subject_id"),
        )
    raise TypeError(
        f"Cannot resolve subject from {type(subject).__name__}; pass a user, an ID, "
        "or a (subject_type, subject_id) tuple."
    )


def resolve_actor(actor: ActorLike | None) -> str | None:
    """Normalize an optional ``granted_by`` actor into a string identifier."""
    if actor is None:
        return None
    if isinstance(actor, type):
        raise TypeError(
            f"Expected a user instance, ID, or None for granted_by, got class {actor.__name__!r}."
        )
    if isinstance(actor, (int, str, UUID)) and not isinstance(actor, bool):
        return _stringify_id(actor, "granted_by")
    for method_name in ("auth_id", "get_auth_identifier"):
        method = getattr(actor, method_name, None)
        if callable(method):
            return _stringify_id(method(), "granted_by")
    actor_id = getattr(actor, "id", None)
    if actor_id is not None:
        return _stringify_id(actor_id, "granted_by")
    raise TypeError(
        f"Cannot resolve granted_by from {type(actor).__name__}; pass a user, an ID, or None."
    )


class Base(orm.Model, DeclarativeBase):
    """Base class for ``karu_contrib.sharing`` models."""


class ResourceShare(Base):
    """A row-level grant giving a subject a role on a resource."""

    __tablename__ = TABLE_NAME

    id: Mapped[int] = mapped_column(primary_key=True, init=False)
    resource_type: Mapped[str] = mapped_column(sa.String(100), index=True)
    resource_id: Mapped[str] = mapped_column(sa.String(255), index=True)
    subject_id: Mapped[str] = mapped_column(sa.String(255), index=True)
    role: Mapped[str] = mapped_column(sa.String(64))
    subject_type: Mapped[str] = mapped_column(sa.String(64), default="user", index=True)
    granted_by: Mapped[str | None] = mapped_column(sa.String(255), default=None)
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime, default=None, index=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, init=False, insert_default=now)
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime,
        init=False,
        insert_default=now,
        onupdate=now,
    )

    __table_args__ = (
        sa.UniqueConstraint(
            "resource_type",
            "resource_id",
            "subject_type",
            "subject_id",
            name="uq_sharing_resource_shares_target",
        ),
        sa.Index(
            "ix_sharing_resource_shares_subject_lookup",
            "subject_type",
            "subject_id",
            "resource_type",
        ),
        sa.Index(
            "ix_sharing_resource_shares_resource_lookup",
            "resource_type",
            "resource_id",
        ),
    )

    def is_expired(self, *, at: datetime | None = None) -> bool:
        """Return whether this share has expired at ``at`` (defaults to ``karu.dates.now()``)."""
        moment = normalize_moment(at, label="at")
        if self.expires_at is None:
            return False
        return self.expires_at <= moment
