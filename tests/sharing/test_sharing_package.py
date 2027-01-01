"""Package contract, configuration validation, and multi-app isolation tests."""

from __future__ import annotations

import pytest
from karu import StartupError
from karu.testing import TestClient
from karu.testing.contracts import contract_package
from sharing.conftest import ROLE_HIERARCHY, make_options

from karu_contrib.sharing import SharingPackage, grant, has_access


@pytest.mark.parametrize(
    "package",
    [SharingPackage(), SharingPackage(roles=ROLE_HIERARCHY)],
)
async def test_sharing_package_passes_contract(package: SharingPackage, database: str) -> None:
    await contract_package(package, env={"DB_URL": database})


@pytest.mark.parametrize(
    "bad_roles",
    [
        {"": ("viewer",)},
        {"editor": "viewer"},
        {"editor": ("",)},
        "not-a-mapping",
    ],
)
async def test_invalid_role_hierarchy_fails_fast_on_startup(bad_roles: object) -> None:
    package = SharingPackage(roles=bad_roles)  # ty: ignore[invalid-argument-type]
    with pytest.raises(StartupError):
        async with TestClient(make_options(package)):
            pass


async def test_two_apps_have_isolated_role_hierarchies() -> None:
    first_pkg = SharingPackage(roles={"editor": ("viewer",), "viewer": ()})
    second_pkg = SharingPackage()

    async with TestClient(make_options(first_pkg)) as first, first.refresh_database():
        await grant(("doc", 1), "alice", "editor")
        assert await has_access(("doc", 1), "alice", role="viewer")

    async with TestClient(make_options(second_pkg)) as second, second.refresh_database():
        await grant(("doc", 1), "alice", "editor")
        assert not await has_access(("doc", 1), "alice", role="viewer")
        assert await has_access(("doc", 1), "alice", role="editor")


async def test_missing_package_raises_helpful_lookup_error() -> None:
    async with TestClient(make_options(include_package=False)) as client, client.refresh_database():
        with pytest.raises(LookupError, match=r"SharingPackage\(\)"):
            await grant(("doc", 1), "alice", "viewer")
