"""Runtime settings and list definitions for ``karu_contrib.newsletter``."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from karu import App, Brand
from karu.auth import Ability
from karu.rate import Throttle

from karu_contrib.newsletter.throttling import DeliveryLimits

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


@dataclass(frozen=True, slots=True)
class ListConfig:
    """A newsletter topic/audience list declared on ``NewsletterPackage(lists=...)``."""

    slug: str
    name: str
    description: str = ""
    is_default: bool = True
    is_public: bool = True
    from_name: str = ""
    from_email: str = ""
    reply_to: str = ""
    welcome_subject: str = ""
    welcome_markdown: str = ""

    def validate(self, problems: list[Exception]) -> None:
        if not self.slug or not _SLUG_RE.fullmatch(self.slug) or len(self.slug) > 100:
            problems.append(
                ValueError(
                    f"ListConfig slug {self.slug!r} must be lowercase ASCII letters, digits, "
                    "and hyphens (max 100 chars)."
                )
            )
        if not self.name.strip() or len(self.name.strip()) > 120:
            problems.append(
                ValueError(f"ListConfig {self.slug!r} must have a non-empty name (max 120 chars).")
            )


@dataclass(frozen=True, slots=True)
class Settings:
    """Validated settings registered on the app via ``r.services(settings)``."""

    can_edit: Ability[Any]
    editor_path: str
    public_path: str
    default_locale: str
    lists: tuple[ListConfig, ...]
    require_double_opt_in: bool
    enable_archive: bool
    archive_per_page: int
    track_opens: bool
    track_clicks: bool
    subscribe_throttle: Throttle | None
    from_email: str | None
    from_name: str
    delivery_limits: DeliveryLimits
    reply_to: str = ""
    postal_address: str = ""
    footer_text: str = ""
    welcome_subject: str = ""
    welcome_markdown: str = ""
    bounce_webhook_secret: str = ""
    newsletters_dir: Path | None = None
    brand: Brand | None = None

    def brand_of(self, app: App) -> Brand:
        """Return the package's brand override, or the app's own ``Brand``."""
        return self.brand if self.brand is not None else app.brand

    def site_name(self, app: App) -> str:
        """Return the sender/site display name used in emails and public pages."""
        return self.from_name or app.config.app.name
