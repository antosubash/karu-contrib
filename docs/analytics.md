# karu_contrib.analytics

Self-hosted, privacy-first **page-visit** and **operational** analytics for [Karu](https://github.com/antosubash/karu) applications — backed by SQLite or PostgreSQL with zero external services or tracking cookies.

## Setup

Install the extra, add `AnalyticsPackage()` to `Options(packages=...)`, and run migrations:

```bash
uv add "karu-contrib[analytics]"
```

```python
from karu import Options
from karu_contrib.analytics import AnalyticsPackage

options = Options(
    packages=(
        AnalyticsPackage(
            path="/analytics",
            can_view=lambda user: user.is_admin,  # required outside APP_ENV=local
        ),
    ),
)
```

```bash
uv run python main.py migrate
```

## Access Control

- When `can_view` is omitted (`None`), access is allowed in `APP_ENV=local` and fails closed with **`403 Forbidden`** in all other environments.
- When `can_view` (or `can_manage`) is provided, an authenticated user is **required**: unauthenticated guests (including browser requests) receive **`401 Unauthorized`** *before* `can_view` is called, and authenticated users denied by `can_view` receive **`403 Forbidden`**.
- Like `karu_contrib.monitor`, `AnalyticsPackage` does not mount its own `/login` route — sign in via your application (or `karu_contrib.admin`) first, or use `client.acting_as(user)` in tests.

## What It Tracks

### Page Visits (Cookieless & Server-Side)
Because Karu handles both full HTML responses and Inertia navigations (`X-Inertia: true`) on the server, `AnalyticsMiddleware` captures page visits without a third-party script or cookies:

- **Page views & daily unique visitors:** hashed daily using `HMAC-SHA256` with a domain-separated HKDF subkey from `karu.crypt.current().sign_keys(domain="analytics:visitor")` — raw IP addresses are never stored.
- **Top pages & matched routes**, external referrer hosts (query strings stripped), UTM parameters (`utm_source`, `utm_medium`, `utm_campaign`), device class, browser family, OS, locale, and average response latency.
- **Automatic noise filtering:** skips bots/crawlers, non-`GET` / non-page responses, and system paths (`/up`, `/ready`, `/metrics`, `/storage`, `/vendor`, `/admin`, `/monitor`, `/analytics`).

### Operations Analytics
Aggregated over `24h`, `7d`, `30d`, and `90d` windows:

- **HTTP routes:** request counts, `5xx` error rates, and latency by `METHOD /route`.
- **Queue jobs, scheduled tasks & workflows:** counts, error/skip rates, and durations.
- **Auth & active users:** login/failure/verification/password-reset events and hashed daily active users (DAU/WAU/MAU).
- **AI usage:** token counts by agent and model (`AIUsageRecorded`).
- **Custom business operations:**

```python
from karu_contrib.analytics import track

await track("checkout.completed", value=49.0)
```

## Boot-Time vs. Runtime Configuration

Only `ANALYTICS_ENABLED` (`true` by default) and `AnalyticsPackage(...)` options (`path`, `can_view`, `can_manage`, `session`, `brand`, `flush_interval`, `max_buffer`) are fixed at boot.

Live runtime settings live on `karu.settings` and can be changed without restarting at `/analytics/settings`:

- `analytics.recording` (bool, default `True`)
- `analytics.track_pages` (bool, default `True`)
- `analytics.track_operations` (bool, default `True`)
- `analytics.ignore_bots` (bool, default `True`)
- `analytics.track_users` (bool, default `True`)
- `analytics.ignored_paths` (str)
- `analytics.retention_days` (int, default `90`)

## Optional `karu_contrib.admin` Integration

```python
from karu_contrib.admin import AdminPackage
from karu_contrib.analytics.admin import analytics_admin_pages

AdminPackage(
    ...,
    pages=analytics_admin_pages(),
)
```

## CLI Commands

- `python main.py analytics:summary [--window=7d]` — print a quick page-visit and operations summary
- `python main.py analytics:prune [--days=90]` — delete rollups and daily uniques older than the retention window (also scheduled daily when `croniter` is installed)
- `python main.py analytics:clear` — delete all stored analytics data

## Testing Helpers

All helpers in `karu_contrib.analytics.testing` read the active `UnitScope` and take **no `app` argument** — call them inside `async with client.app.scope():`.

```python
from karu_contrib.analytics import track
from karu_contrib.analytics.testing import (
    assert_operation_tracked,
    assert_page_visited,
    assert_unique_visitors,
    flush_analytics,
)

# Flush buffered events explicitly before querying summaries
async with client.app.scope():
    await flush_analytics()
```

```python
# Assert a page visit was recorded (flushes the buffer automatically)
(await client.get("/articles")).assert_ok()
async with client.app.scope():
    await assert_page_visited("/articles")
    await assert_unique_visitors(1)
```

```python
# Assert a custom or built-in operation was tracked (flushes automatically)
async with client.app.scope():
    await track("checkout.completed", value=49.0)
    await assert_operation_tracked("checkout.completed")
```
