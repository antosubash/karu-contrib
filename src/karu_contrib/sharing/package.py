"""Karu package integration for ``karu_contrib.sharing``."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from karu import Registrar

from karu_contrib.sharing.manager import ShareManager
from karu_contrib.sharing.migrations import MIGRATIONS

__all__ = ["SharingPackage"]


@dataclass(frozen=True, slots=True)
class SharingPackage:
    """Register row-level resource sharing on a Karu App.

    Add with ``Options(packages=(SharingPackage(),))`` or configure an optional role hierarchy::

        SharingPackage(
            roles={
                "owner": ("editor", "viewer"),
                "editor": ("viewer",),
                "viewer": (),
            },
        )
    """

    roles: Mapping[str, Sequence[str]] | None = None
    """Optional role hierarchy mapping each role name to the roles it implies."""

    def register(self, r: Registrar) -> None:
        manager = ShareManager(roles=self.roles)
        r.services(manager)
        r.migrations(*MIGRATIONS)
