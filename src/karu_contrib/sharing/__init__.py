"""Generic row-level resource sharing for Karu applications."""

from karu_contrib.sharing.manager import (
    ShareManager,
    get_share,
    grant,
    has_access,
    list_shared_ids,
    list_shares,
    prune_expired,
    revoke,
    revoke_all,
    share_manager,
)
from karu_contrib.sharing.migrations import MIGRATIONS, create_sharing_tables, sharing_migration
from karu_contrib.sharing.models import (
    TABLE_NAME,
    ResourceRef,
    ResourceShare,
    SubjectRef,
)
from karu_contrib.sharing.package import SharingPackage
from karu_contrib.sharing.policies import can_access_shared
from karu_contrib.sharing.queries import shared_resource_ids_subquery, where_accessible

__all__ = [
    "MIGRATIONS",
    "TABLE_NAME",
    "ResourceRef",
    "ResourceShare",
    "ShareManager",
    "SharingPackage",
    "SubjectRef",
    "can_access_shared",
    "create_sharing_tables",
    "get_share",
    "grant",
    "has_access",
    "list_shared_ids",
    "list_shares",
    "prune_expired",
    "revoke",
    "revoke_all",
    "share_manager",
    "shared_resource_ids_subquery",
    "sharing_migration",
    "where_accessible",
]
