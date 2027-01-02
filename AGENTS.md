# karu-contrib — Agent Guide

`karu-contrib` ships official feature-specific and domain-specific modules for the [Karu](https://github.com/antosubash/karu) framework as a single PyPI distribution (`karu-contrib`) with isolated submodules under `src/karu_contrib/`.

## Core vs. Contrib

- **`karu` is the framework:** spine, foundational web/infrastructure primitives, and general-purpose extension hooks.
- **`karu-contrib` holds everything feature-specific or domain-specific:** opt-in `Package` modules (`admin`, `analytics`, `content`, `ml`, `monitor`, `pages`, `sharing`, `teams`, and future vertical modules) with their own opinionated UIs, routes, or domain tables.
- **When something is missing in `karu`:** never work around it by importing private `karu._*` internals or duplicating framework plumbing here. Open a **Framework feature or hook request** issue on [`antosubash/karu`](https://github.com/antosubash/karu/issues/new/choose) explaining what is missing and why it belongs in core, land the general-purpose hook in `karu` first, and then build the feature here on top of it.

## Module Boundaries

- Each module lives under `src/karu_contrib/<module>/` with its own tests under `tests/<module>/` and docs under `docs/<module>.md`.
- `karu_contrib/__init__.py` must never eagerly import submodules.
- Every module must use only `karu`'s public API (no imports from private `karu._*` modules).
- Cross-module imports inside `karu_contrib` are disallowed unless explicitly listed in `ALLOWED_CROSS_IMPORTS` in `tests/test_boundaries.py` (currently `content -> pages`, optional `teams -> admin`, optional `monitor -> admin`, optional `analytics -> admin`).
- `src/karu_contrib/_frame/` is private and shared by the modules with pages of their own: the style of the frame, the menu and its icons. It imports no module. A module adds it with `add_frame(r, "<module>")`, which serves it under the module's own name. Change the menu there, not in a copy. What only one module shows stays in that module.
- Every `Package` subclass must pass `karu.testing.contracts.contract_package()`.

## Commands

- Sync environment: `uv sync --dev`
- Lint: `uv run ruff check .`
- Format check: `uv run ruff format --check .`
- Type check: `uv run ty check src tests`
- Run tests: `uv run pytest -n 4 -m "not e2e"`
- Run boundary tests: `uv run pytest tests/test_boundaries.py`
