"""Locate bundled markdown documentation for ``karu-contrib``."""

from __future__ import annotations

from pathlib import Path

__all__ = ["docs_path"]


def docs_path() -> Path:
    """Return the directory containing ``karu-contrib`` markdown guides.

    In built wheels, ``docs/*.md`` are force-included directly inside this package
    directory (``karu_contrib/_docs/``). In editable source checkouts, falls back
    to the repository's top-level ``docs/`` directory.
    """
    bundled = Path(__file__).resolve().parent
    if any(bundled.glob("*.md")):
        return bundled
    if len(bundled.parents) > 2:
        repo_docs = bundled.parents[2] / "docs"
        if repo_docs.is_dir():
            return repo_docs
    return bundled
