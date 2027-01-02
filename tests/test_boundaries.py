"""Enforce module isolation and public-API boundaries across karu_contrib."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "karu_contrib"
MODULES = (
    "admin",
    "analytics",
    "content",
    "ml",
    "monitor",
    "newsletter",
    "pages",
    "sharing",
    "teams",
)

# Explicit cross-module edges allowed between contrib modules.
# Optional integrations (teams/monitor/analytics/newsletter -> admin, newsletter -> pages,
# content -> newsletter) must remain optional at runtime.
ALLOWED_CROSS_IMPORTS: dict[str, set[str]] = {
    "admin": set(),
    "analytics": {"admin"},
    "content": {"pages", "newsletter"},
    "ml": set(),
    "monitor": {"admin"},
    "newsletter": {"admin", "pages"},
    "pages": set(),
    "sharing": set(),
    "teams": {"admin"},
}

SHARED = "_frame"  # the style and the menu of every module's pages. It imports no module itself.


def _iter_imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.append(node.module)
    return names


def test_root_package_does_not_eagerly_import_submodules() -> None:
    mods = ",".join(repr(m) for m in MODULES)
    code = (
        "import sys, karu_contrib; "
        f"loaded = [m for m in ({mods},) if f'karu_contrib.{{m}}' in sys.modules]; "
        "assert not loaded, f'Eagerly imported submodules: {loaded}'"
    )
    res = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr or res.stdout


def test_module_import_boundaries() -> None:
    violations: list[str] = []
    for mod in (*MODULES, SHARED, "_docs"):
        allowed = ALLOWED_CROSS_IMPORTS.get(mod, set())
        mod_dir = SRC_ROOT / mod
        for py_file in sorted(mod_dir.rglob("*.py")):
            rel = py_file.relative_to(SRC_ROOT)
            for imported in _iter_imports(py_file):
                if imported.startswith("karu._"):
                    violations.append(f"{rel}: imports private karu module {imported!r}")
                elif imported.startswith("karu_contrib."):
                    parts = imported.split(".")
                    if len(parts) >= 2 and parts[1] not in {mod, SHARED, *allowed}:
                        violations.append(
                            f"{rel}: disallowed cross-module import {imported!r} "
                            f"(allowed for {mod}: {sorted(allowed)})"
                        )
    assert not violations, "Module boundary violations:\n" + "\n".join(violations)


def test_modules_matches_src_subdirectories() -> None:
    discovered = {
        p.name
        for p in SRC_ROOT.iterdir()
        if p.is_dir() and not p.name.startswith("_") and not p.name.startswith(".")
    }
    assert set(MODULES) == discovered, (
        f"MODULES {sorted(MODULES)} does not match non-private subdirectories under "
        f"{SRC_ROOT}: {sorted(discovered)}"
    )
