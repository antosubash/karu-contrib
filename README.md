# karu-contrib

Official contrib modules for the [Karu](https://github.com/antosubash/karu) full-stack Python web framework, shipped as a single Python package with per-module optional extras and strict module boundaries.

## Modules

| Module | Import | Extra | Guide |
| --- | --- | --- | --- |
| Admin panel | `karu_contrib.admin` | `karu-contrib[admin]` | [docs/admin.md](docs/admin.md) |
| Page visits & operations analytics | `karu_contrib.analytics` | `karu-contrib[analytics]` | [docs/analytics.md](docs/analytics.md) |
| Content collections | `karu_contrib.content` | `karu-contrib[content]` | [docs/content.md](docs/content.md) |
| Model serving (ML) | `karu_contrib.ml` | `karu-contrib[ml]` | [docs/ml.md](docs/ml.md) |
| Activity & health monitor | `karu_contrib.monitor` | `karu-contrib[monitor]` | [docs/monitor.md](docs/monitor.md) |
| Newsletter & campaigns | `karu_contrib.newsletter` | `karu-contrib[newsletter]` | [docs/newsletter.md](docs/newsletter.md) |
| Drag-and-drop page builder | `karu_contrib.pages` | `karu-contrib[pages]` | [docs/pages.md](docs/pages.md) |
| Row-level resource sharing | `karu_contrib.sharing` | `karu-contrib[sharing]` | [docs/sharing.md](docs/sharing.md) |
| Teams, roles & permissions | `karu_contrib.teams` | `karu-contrib[teams]` | [docs/teams.md](docs/teams.md) |

## Installation

Install only the extras you need:

```bash
uv add "karu-contrib[admin]"
uv add "karu-contrib[content,teams]"
uv add "karu-contrib[all]"
```

## Development

```bash
uv sync --dev
uv run ruff check .
uv run ruff format --check .
uv run ty check src tests
uv run pytest -n 4
```

To test against a local checkout of `karu`:

```bash
uv run --with-editable ../karu/packages/karu pytest -n 4
```
