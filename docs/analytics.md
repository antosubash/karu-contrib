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

```python
from karu_contrib.analytics.testing import (
    assert_operation_tracked,
    assert_page_visited,
    assert_unique_visitors,
    flush_analytics,
)
```
