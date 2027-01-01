"""An admin panel for Karu apps."""

from karu_contrib.admin.access import is_member
from karu_contrib.admin.extensions import AdminPages, page
from karu_contrib.admin.history import record_change
from karu_contrib.admin.models import AdminMember
from karu_contrib.admin.package import AdminPackage
from karu_contrib.admin.resources import Resource
from karu_contrib.admin.rules import anyone
from karu_contrib.admin.tenants import in_tenant
from karu_contrib.admin.uploads import Upload

__all__ = [
    "AdminMember",
    "AdminPackage",
    "AdminPages",
    "Resource",
    "Upload",
    "anyone",
    "in_tenant",
    "is_member",
    "page",
    "record_change",
]
