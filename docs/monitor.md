# karu-monitor

In-app activity inspector and health monitor for [Karu](https://github.com/antosubash/karu) applications.

`karu-monitor` combines a correlated activity inspector (requests, SQL queries, exceptions, jobs, schedule, workflows, auth, logs, models, outbound HTTP, mail, cache, commands, and broadcasts grouped by `batch_id`) with time-bucketed production health aggregates (`1h`, `6h`, `24h`, `7d` charts and leaderboards).

## Setup

Add `MonitorPackage()` to `Options(packages=...)` in `app/bootstrap.py` and run migrations:

```python
from karu import Options
from karu_contrib.monitor import MonitorPackage

options = Options(
    packages=(
        MonitorPackage(
            path="/monitor",
            can_view=lambda user: user.is_admin,  # required outside APP_ENV=local
        ),
    ),
)
```

```bash
uv run python main.py migrate
```

## Access Control

- When `can_view` is omitted (`None`), access is allowed in `APP_ENV=local` and denied with **`403 Forbidden`** in all other environments.
- When `can_view` (or `can_manage`) is provided, an authenticated user is **required**: unauthenticated guests receive **`401 Unauthorized`** *before* `can_view` is called. Authenticated users for whom `can_view` returns `False` receive **`403 Forbidden`**.
- `MonitorPackage` does not mount its own `/login` page — sign in through your application's session (or `admin`) before visiting `/monitor`, or authenticate test requests with `client.acting_as(...)`.

## Boot-Time vs. Runtime Configuration

Only `MONITOR_ENABLED` (`true` by default) and `MonitorPackage(...)` options (`path`, `can_view`, `can_manage`, `session`, `brand`) are fixed at boot.

Everything else is registered on `karu.settings` and can be changed live without restarting at **`/monitor/settings`** (or via `python main.py settings:set`):

- **Recording & sampling:** `monitor.recording`, `monitor.sample_rate` (`1.0` locally, `0.0` in production), `monitor.record_errors`
- **Aggregates:** `monitor.aggregates_enabled`, `monitor.aggregate_days`
- **Thresholds & retention:** `monitor.slow_request_ms`, `monitor.slow_query_ms`, `monitor.n_plus_one_threshold`, `monitor.max_payload_bytes`, `monitor.ignored_paths`, `monitor.retention_hours`
- **Per-watcher toggles:** `monitor.watch_requests`, `monitor.watch_queries`, `monitor.watch_exceptions`, `monitor.watch_jobs`, `monitor.watch_schedule`, `monitor.watch_workflows`, `monitor.watch_auth`, `monitor.watch_logs`, `monitor.watch_models` (default `False`), `monitor.watch_http_client`, `monitor.watch_mail`, `monitor.watch_cache`, `monitor.watch_commands`, `monitor.watch_broadcasts`

## Live SSE Stream

`GET /monitor/stream` streams newly recorded entries as Server-Sent Events (behind `RequireMonitorView`). Pass `?after=<entry_id>` (or `Last-Event-ID`), optional `?type=request`, and `?once=1` for single-poll checks.

## Optional `karu-admin` Integration

When `karu-admin` is installed, add a Monitor summary page to the admin panel sidebar:

```python
from karu_contrib.admin import AdminPackage
from karu_contrib.monitor.admin import monitor_admin_pages

AdminPackage(
    ...,
    pages=monitor_admin_pages(),
)
```

## Testing

Use `client.acting_as(...)` when testing `/monitor` routes behind `can_view`, and use `karu_contrib.monitor.testing` inside `async with client.app.scope():` to catch regressions automatically:

```python
from karu_contrib.monitor.testing import (
    assert_no_exceptions,
    assert_no_n_plus_one,
    assert_no_slow_queries,
    assert_recorded,
)

# Unauthenticated guests get 401 when can_view is set
(await client.get("/monitor")).assert_status(401)

# Authenticate as an allowed user to inspect /monitor
client.acting_as(admin_user)
(await client.get("/monitor")).assert_ok()

# Run monitor assertions inside the app scope
async with client.app.scope():
    await assert_recorded("request")
    await assert_no_exceptions()
    await assert_no_n_plus_one()
    await assert_no_slow_queries(over_ms=100.0)
```

## Commands

- `python main.py monitor:prune [--hours=24]` — delete entries and aggregates older than their retention windows (also scheduled hourly when `croniter` is installed)
- `python main.py monitor:clear` — delete all recorded entries, tags, and aggregates
- `python main.py monitor:pause` / `python main.py monitor:resume` — toggle `monitor.recording`
