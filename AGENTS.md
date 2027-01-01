# karu-contrib — Agent Guide

`karu-contrib` ships official add-on modules for the [Karu](https://github.com/antosubash/karu) framework as a single PyPI distribution with isolated submodules under `src/karu_contrib/`.

## Module Boundaries

- Each module lives under `src/karu_contrib/<module>/` with its own tests under `tests/<module>/` and docs under `docs/<module>.md`.
- `karu_contrib/__init__.py` must never eagerly import submodules.
- Every module must use only `karu`'s public API (no imports from private `karu._*` modules).
- Cross-module imports inside `karu_contrib` are disallowed unless explicitly listed in `ALLOWED_CROSS_IMPORTS` in `tests/test_boundaries.py` (currently `content -> pages`, optional `teams -> admin`, optional `monitor -> admin`).

## Commands

- Sync environment: `uv sync --dev`
- Lint: `uv run ruff check .`
- Format check: `uv run ruff format --check .`
- Type check: `uv run ty check src tests`
- Run tests: `uv run pytest -n 4`
- Run boundary tests: `uv run pytest tests/test_boundaries.py`
