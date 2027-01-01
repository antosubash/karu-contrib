"""Authorization policy helpers for row-level shared resources."""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

from karu_contrib.sharing.manager import has_access, normalize_role_filter
from karu_contrib.sharing.models import ResourceLike, ResourceRef, resolve_subject

__all__ = ["can_access_shared"]


async def can_access_shared(
    user: Any,
    resource: ResourceLike,
    *,
    role: str | None = None,
    roles: Collection[str] | None = None,
    owner_attr: str | None = "user_id",
) -> bool:
    """Return whether ``user`` owns ``resource`` or holds a matching active share on it.

    Returns ``False`` when ``user`` is ``None`` (unauthenticated guest). Owners (matching
    ``getattr(resource, owner_attr)``) are always granted access regardless of ``role`` / ``roles``.
    """
    normalize_role_filter(role, roles)
    if user is None:
        return False

    subj = resolve_subject(user)
    if (
        owner_attr is not None
        and (subj.subject_type == "user" or owner_attr != "user_id")
        and not isinstance(resource, (tuple, ResourceRef))
    ):
        owner_id = getattr(resource, owner_attr, None)
        if owner_id is not None and str(owner_id) == subj.subject_id:
            return True

    return await has_access(resource, subj, role=role, roles=roles)
