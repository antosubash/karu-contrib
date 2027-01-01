"""Package contract tests for MLPackage."""

from __future__ import annotations

from karu.testing.contracts import contract_package

from karu_contrib.ml import MLPackage


async def test_ml_package_passes_contract() -> None:
    await contract_package(MLPackage())
