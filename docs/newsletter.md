# karu-contrib.newsletter

Self-hosted newsletter engine for [Karu](https://github.com/antosubash/karu) applications: multiple audience lists, double opt-in, subscriber preference center, RFC 8058 one-click unsubscribe, Markdown + optional visual Page Builder block authoring, scheduled sending, public web archive, CSV import/export, and HMAC-signed open & click tracking.

## Installation

```bash
uv add "karu-contrib[newsletter]"
```

## Quick Start

Register `NewsletterPackage` in `app/bootstrap.py`:

```python
from karu import Options
from karu.auth import ModelUsers
from karu_contrib.newsletter import ListConfig, NewsletterPackage, anyone

Options(
    packages=(
        NewsletterPackage(
            can_edit=anyone,  # or lambda user: user.is_staff, or an Ability
            lists=(
                ListConfig(
                    slug="weekly", name="Weekly Digest", description="Top stories every Friday"
                ),
                ListConfig(slug="releases", name="Release Notes", is_default=False),
            ),
        ),
    ),
    users=ModelUsers(User),
)
```

Run migrations to create the `newsletter_*` tables:

```bash
python main.py migrate
```

Open `/newsletter-studio` to manage issues, subscribers, and lists, or visit `/newsletter` for the public signup form and web archive.

## Features

- **Multiple Lists & Preference Center:** Declare lists via `NewsletterPackage(lists=...)` or manage them in `/newsletter-studio/lists`. Every email includes a signed link to `/newsletter/preferences/{subscriber}` where readers can update their name, toggle public lists, or unsubscribe from all.
- **Double Opt-In & Anti-Enumeration:** Public signups at `POST /newsletter/subscribe` include per-network throttling, honeypot field, same-origin checks, background processing, and at most 3 confirmation emails per address per day. Confirmation and unsubscribe links are scanner-safe (`GET` page -> `POST` submit).
- **One-Click Unsubscribe (RFC 8058):** Every sent issue includes signed `List-Unsubscribe` and `List-Unsubscribe-Post: List-Unsubscribe=One-Click` headers derived via HMAC-SHA256 (verified against `APP_KEY` and `APP_PREVIOUS_KEYS`).
- **Queued Idempotent Delivery & SMTP Rate Limits:** `dispatch_issue()` creates unique `(issue_id, subscriber_id)` delivery rows and runs `newsletter.send_issue` on `karu.queue` in bounded batches. Configure `NewsletterPackage(delivery_limits=DeliveryLimits(...))` (or presets `DeliveryLimits.conservative()` / `DeliveryLimits.strict_smtp()`) to enforce cluster-wide `per_second`, `per_minute`, `per_hour`, and `per_day` quotas via `karu.rate`, inter-email pacing (`delay_between_emails`), batch sizing (`batch_size` / `batch_pause_seconds`), and automatic retry with backoff for explicit transient SMTP `421`/`450`/`451`/`452`/`429` deferrals while never double-sending permanent `5xx` or ambiguous timeouts.

```python
from karu_contrib.newsletter import DeliveryLimits, NewsletterPackage, anyone

NewsletterPackage(
    can_edit=anyone,
    delivery_limits=DeliveryLimits(
        per_minute=20,
        per_hour=100,
        per_day=500,
        batch_size=25,
        batch_pause_seconds=10.0,
        delay_between_emails=1.0,
        max_retries=4,
    ),
)
```
- **Scheduled Sending:** Set `scheduled_at` on any draft issue. When `karu[schedule]` is installed, `newsletter:scheduled-issues` runs every minute (with `without_overlapping()` and `on_one_server()`). You can also run `python main.py newsletter:schedule-run`.
- **Markdown (`.md`) Files & Visual Page Builder:**
  - **Studio `.md` import:** Upload a `.md` file or paste Markdown with optional YAML (`---`) or TOML (`+++`) frontmatter (`subject`, `slug`, `preview_text`, `list`, `locale`, `is_public`, `scheduled_at`) right from `/newsletter-studio/issues`.
  - **Folder sync (`newsletters_dir`):** Set `NewsletterPackage(newsletters_dir=Path("newsletters"))` and run `python main.py newsletter:sync` (or `--prune` to remove deleted drafts) to sync `.md` files from disk into draft/scheduled issues without modifying sent issues.
  - **Visual Page Builder:** Pair with `karu_contrib.pages.PagesPackage` to click **Open Visual Page Builder** directly on New or Edit Issue screens, design issues with visual blocks, and embed the `newsletter-signup` block on any page.
- **Open & Click Tracking:** Enabled by default (`track_opens=True`, `track_clicks=True`). Tracking pixels (`/newsletter/t/o/{token}`) and link redirects (`/newsletter/t/c/{token}`) are HMAC-signed to prevent forged metrics and open-redirect abuse.
- **Bounce & Complaint Suppression:** Automatic hard-bounce (`550`/`551`/`552`/`553`/`554`) suppression during SMTP delivery, programmatic `record_bounce()` / `record_complaint()`, and an authenticated `POST /newsletter/webhooks/bounce` endpoint (`bounce_webhook_secret`). Suppressed addresses are never re-mailed automatically.
- **Compliance & Sender Overrides:** Configure `postal_address`, `footer_text`, `from_email`, `from_name`, and `reply_to` on `NewsletterPackage` (or override sender & automated welcome emails per list via `ListConfig` or Studio).
- **Email-Safe Visual Blocks & Personalization:** Visual Page Builder issues automatically inline email-safe styles (`inline_email_styles`) for inbox compatibility. Both subjects and bodies support safe merge tags like `{{ first_name | default("there") }}` and `{{ name }}`.
- **Editor Productivity:** Reusable templates (`Save as template`, `?template={id}`), one-click **Duplicate**, **Pause / Resume sending**, **Retry failed**, live confirmed recipient counts in the audience dropdown, and a formatting + image upload toolbar for the written editor.
- **Automated Welcome Emails, Tags, Segments & Bulk Actions:** Send automated welcome emails on confirmation, tag subscribers and track signup sources/UTMs, target audience segments (`joined_30d`, `never_opened`, `tag:<name>`), apply bulk actions in Studio, and inspect per-subscriber email activity history.
- **Public Web Archive, RSS/Atom Feeds & Embeddable Form:** Sent public issues are available at `/newsletter`, `/newsletter/feed.xml` (RSS 2.0), and `/newsletter/atom.xml` (Atom 1.0), plus a copy-paste HTML embed snippet on `/newsletter-studio/lists`.
- **CSV Import & Export:** Export filtered subscribers (including `tags` and `source`) as formula-safe CSV or import subscribers from CSV files in Studio or via `python main.py newsletter:import`.
- **Internationalization:** Ships with complete English and Spanish (`es`) translations verified by `assert_translations_complete`.
- **Optional Integrations:**
  - **Admin panel:** `AdminPackage(pages=newsletter_admin_pages())` from `karu_contrib.newsletter.admin`.
  - **Content Studio:** When paired with `karu_contrib.content.ContentPackage`, entries gain a **Send as Newsletter** button and public content pages show a signup form pointing to `/newsletter/subscribe`.

## Events

`SubscriberConfirmed`, `SubscriberUnsubscribed`, `SubscriberPreferencesUpdated`, `NewsletterSent`, `NewsletterOpened`, and `NewsletterClicked` are dispatched through the app's event bus.

## CLI Commands

| Command | What it does |
| --- | --- |
| `newsletter:subscribers [--status]` | List newsletter subscribers |
| `newsletter:lists` | List newsletter lists and confirmed counts |
| `newsletter:send-issue <issue_id>` | Queue a draft or scheduled issue for delivery |
| `newsletter:schedule-run` | Dispatch all due scheduled issues |
| `newsletter:import <file> [--list] [--status]` | Import subscribers from a CSV file |
| `newsletter:sync [directory] [--prune]` | Sync `.md` files with frontmatter into draft/scheduled issues |
