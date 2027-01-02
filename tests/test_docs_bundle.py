"""Tests for bundled karu-contrib markdown docs and the karu.docs entry point."""

from __future__ import annotations

import importlib.metadata
import tomllib
from pathlib import Path

import pytest

from karu_contrib._docs import docs_path

REPO_ROOT = Path(__file__).resolve().parents[1]
EXPECTED_GUIDES = (
    "admin.md",
    "analytics.md",
    "content.md",
    "ml.md",
    "monitor.md",
    "newsletter.md",
    "pages.md",
    "sharing.md",
    "teams.md",
)


@pytest.mark.docs
def test_docs_path_contains_all_module_guides() -> None:
    path = docs_path()
    assert path.is_dir(), f"docs_path() did not return an existing directory: {path}"
    found = {p.name for p in path.glob("*.md")}
    for guide in EXPECTED_GUIDES:
        assert guide in found, f"Missing guide {guide!r} in {path} (found: {sorted(found)})"


@pytest.mark.docs
def test_karu_docs_entry_point_declared_and_loadable() -> None:
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    entry_points = pyproject["project"]["entry-points"]["karu.docs"]
    assert entry_points["karu-contrib"] == "karu_contrib._docs:docs_path"

    force_include = pyproject["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    assert force_include["docs"] == "karu_contrib/_docs"

    discovered = importlib.metadata.entry_points(group="karu.docs")
    matches = [ep for ep in discovered if ep.name == "karu-contrib"]
    assert len(matches) == 1
    assert matches[0].value == "karu_contrib._docs:docs_path"
    assert matches[0].load()() == docs_path()
