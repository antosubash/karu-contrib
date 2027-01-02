"""Package registration for ``karu_contrib.newsletter``."""

from __future__ import annotations

import importlib.util
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from operator import attrgetter
from pathlib import Path

from karu import Brand, Registrar, require_app
from karu.mail import Address
from karu.rate import Throttle
from karu.schedule import Schedule
from karu.session import StartSession

from karu_contrib._frame import add_frame
from karu_contrib.newsletter.commands import (
    ImportSubscribersCommand,
    ListListsCommand,
    ListSubscribersCommand,
    ScheduleRunNewsletterCommand,
    SendIssueCommand,
    SyncNewsletterCommand,
)
from karu_contrib.newsletter.engine import send_newsletter_issue
from karu_contrib.newsletter.migrations import MIGRATIONS
from karu_contrib.newsletter.pages_integration import register_pages_component
from karu_contrib.newsletter.routes import routes_at
from karu_contrib.newsletter.rules import Rule, ability, no_one
from karu_contrib.newsletter.scheduling import run_scheduled_issues
from karu_contrib.newsletter.settings import ListConfig, Settings
from karu_contrib.newsletter.throttling import DeliveryLimits

__all__ = ["NewsletterPackage"]

_HERE = Path(__file__).parent
_LOCALE_RE = re.compile(r"^[a-z]{2,3}(?:-[a-z0-9]{2,8})*$")


@dataclass(frozen=True, slots=True)
class NewsletterPackage:
    """Self-hosted newsletter, lists, preference center, web archive, and analytics for Karu.

    Add with ``Options(packages=(NewsletterPackage(can_edit=...),))``.
    """

    can_edit: Rule = no_one
    """Who may open the Newsletter Studio and manage issues, lists, and subscribers."""

    editor_path: str = "/newsletter-studio"
    """Base URL path for the Newsletter Studio."""

    public_path: str = "/newsletter"
    """Base URL path for public signup, confirm, unsubscribe, preferences, archive, tracking."""

    default_locale: str = "en"
    """Default locale tag assigned to new issues."""

    lists: Sequence[ListConfig] = ()
    """Optional declarative lists ensured in the database on first use."""

    require_double_opt_in: bool = True
    """Send a signed 48-hour confirmation link before activating new subscribers."""

    enable_archive: bool = True
    """Serve a public web archive of sent public issues at ``public_path``."""

    archive_per_page: int = 12
    """Number of sent issues per page in the public web archive."""

    track_opens: bool = True
    """Embed a signed 1x1 open-tracking pixel in sent HTML newsletter emails."""

    track_clicks: bool = True
    """Rewrite trackable links in sent HTML newsletter emails through a signed click redirect."""

    subscribe_throttle: Throttle | None = field(
        default_factory=lambda: Throttle(
            10, 600, prefix="karu-newsletter-subscribe", key_fn=attrgetter("ip_network")
        )
    )
    """Per-network rate limit on public signups (``None`` disables throttling)."""

    from_email: str | None = None
    """Optional sender address for newsletter emails (defaults to ``MAIL_FROM_ADDRESS``)."""

    from_name: str = ""
    """Optional sender display name for newsletter emails."""

    reply_to: str = ""
    """Optional Reply-To email address for newsletter replies."""

    postal_address: str = ""
    """Physical mailing address shown in the email footer for CAN-SPAM / GDPR compliance."""

    footer_text: str = ""
    """Optional custom footer line shown in every newsletter email."""

    welcome_subject: str = ""
    """Optional subject line for automated welcome emails sent upon confirmation."""

    welcome_markdown: str = ""
    """Optional Markdown body for automated welcome emails (supports merge tags)."""

    bounce_webhook_secret: str = ""
    """Optional shared secret enabling ``POST {public_path}/webhooks/bounce``."""

    delivery_limits: DeliveryLimits = field(default_factory=DeliveryLimits)
    """SMTP rate limits, batch pacing, and transient 4xx/429 retry rules for mass sends."""

    newsletters_dir: Path | None = None
    """Optional directory of ``.md`` files with frontmatter for ``newsletter:sync``."""

    session: StartSession = field(default_factory=StartSession)
    """Pass your app's ``StartSession`` if it uses a custom store or cookie settings."""

    brand: Brand | None = None
    """Optional ``karu.Brand`` override (defaults to the app's ``Options(brand=...)``)."""

    def register(self, r: Registrar) -> None:
        problems: list[Exception] = []
        editor_prefix = _normalize_prefix(self.editor_path, "editor_path", problems)
        pub_prefix = _normalize_prefix(self.public_path, "public_path", problems)

        if editor_prefix is not None and pub_prefix is not None and editor_prefix == pub_prefix:
            problems.append(
                ValueError(
                    "NewsletterPackage editor_path and public_path cannot both be "
                    f"{editor_prefix!r}."
                )
            )
        if self.archive_per_page < 1 or self.archive_per_page > 100:
            problems.append(
                ValueError("NewsletterPackage archive_per_page must be between 1 and 100.")
            )
        clean_locale = self.default_locale.strip().lower()
        if not clean_locale or not _LOCALE_RE.fullmatch(clean_locale):
            problems.append(
                ValueError(f"NewsletterPackage default_locale {self.default_locale!r} is invalid.")
            )
        if self.from_email is not None:
            try:
                Address(self.from_email, self.from_name)
            except ValueError as exc:
                problems.append(
                    ValueError(
                        f"NewsletterPackage from_email/from_name "
                        f"({self.from_email!r}, {self.from_name!r}) is invalid: {exc}"
                    )
                )
        if self.reply_to:
            try:
                Address(self.reply_to)
            except ValueError as exc:
                problems.append(
                    ValueError(f"NewsletterPackage reply_to {self.reply_to!r} is invalid: {exc}")
                )

        self.delivery_limits.validate(problems)

        seen_slugs: set[str] = set()
        for lst in self.lists:
            lst.validate(problems)
            if lst.slug in seen_slugs:
                problems.append(ValueError(f"Duplicate ListConfig slug {lst.slug!r}."))
            seen_slugs.add(lst.slug)

        if problems or editor_prefix is None or pub_prefix is None:
            r.problems.extend(problems)
            return

        settings = Settings(
            can_edit=ability(self.can_edit),
            editor_path=editor_prefix,
            public_path=pub_prefix,
            default_locale=clean_locale,
            lists=tuple(self.lists),
            require_double_opt_in=self.require_double_opt_in,
            enable_archive=self.enable_archive,
            archive_per_page=self.archive_per_page,
            track_opens=self.track_opens,
            track_clicks=self.track_clicks,
            subscribe_throttle=self.subscribe_throttle,
            from_email=self.from_email,
            from_name=self.from_name,
            delivery_limits=self.delivery_limits,
            reply_to=self.reply_to.strip(),
            postal_address=self.postal_address.strip(),
            footer_text=self.footer_text.strip(),
            welcome_subject=self.welcome_subject.strip(),
            welcome_markdown=self.welcome_markdown,
            bounce_webhook_secret=self.bounce_webhook_secret.strip(),
            newsletters_dir=self.newsletters_dir,
            brand=self.brand,
        )
        r.services(settings)
        r.migrations(*MIGRATIONS)
        r.jobs(send_newsletter_issue)
        r.commands(
            ListSubscribersCommand(),
            ListListsCommand(),
            SendIssueCommand(),
            ScheduleRunNewsletterCommand(),
            ImportSubscribersCommand(),
            SyncNewsletterCommand(),
        )
        r.schedule(_register_schedule)
        r.views("newsletter", _HERE / "views")
        locales_dir = _HERE / "locales"
        if locales_dir.is_dir():
            r.translations(locales_dir)
        r.vendor_assets("newsletter", _HERE / "assets")
        add_frame(r, "newsletter")
        register_pages_component(r)
        r.bare(
            routes_at(
                editor_prefix,
                pub_prefix,
                self.session,
                enable_archive=self.enable_archive,
                subscribe_throttle=self.subscribe_throttle,
            )
        )
        r.on_startup(_check_users)


def _check_users() -> None:
    """Fail fast at startup when the host app did not configure ``Options(users=...)``."""
    if require_app("karu_contrib.newsletter").users is None:
        raise ValueError(
            "NewsletterPackage needs to know the app's users: set Options(users=ModelUsers(User))."
        )


def _register_schedule(schedule: Schedule) -> None:
    """Schedule due newsletter dispatches every minute when ``croniter`` is installed."""
    if importlib.util.find_spec("croniter") is None:
        return
    (
        schedule.call(run_scheduled_issues)
        .every_minute()
        .name("newsletter:scheduled-issues")
        .without_overlapping()
        .on_one_server()
    )


def _normalize_prefix(raw: str, name: str, problems: list[Exception]) -> str | None:
    cleaned = "/" + raw.strip().strip("/")
    if cleaned == "/":
        problems.append(
            ValueError(
                f"NewsletterPackage {name} must be a non-root prefix like '/newsletter-studio'."
            )
        )
        return None
    return cleaned
