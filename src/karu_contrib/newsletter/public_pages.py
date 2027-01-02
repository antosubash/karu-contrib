"""Public page helpers for newsletter status, confirmation, archive, and preferences."""

from __future__ import annotations

from karu import services_of
from karu.i18n import gettext as _
from karu.view import view
from karu.web import Request, Response

from karu_contrib.newsletter.settings import Settings
from karu_contrib.newsletter.urls import address

__all__ = ["dead_link", "public_context", "status_page"]


def public_context(request: Request, **extra: object) -> dict[str, object]:
    """Return common template context for public newsletter pages."""
    settings = services_of(Settings)
    return {
        "brand": settings.brand_of(request.app),
        "site_name": settings.site_name(request.app),
        "archive_enabled": settings.enable_archive,
        "archive_url": address("public.archive.index") if settings.enable_archive else "/",
        "rss_url": address("public.archive.rss") if settings.enable_archive else "",
        "atom_url": address("public.archive.atom") if settings.enable_archive else "",
        "subscribe_url": address("public.subscribe"),
        **extra,
    }


async def status_page(request: Request, heading: str, message: str, status: int = 200) -> Response:
    """Render a friendly public status page."""
    return view(
        "newsletter::public/status",
        public_context(request, heading=heading, message=message),
        status=status,
    )


async def dead_link(request: Request) -> Response:
    """Answer an expired, replaced, or tampered confirm/unsubscribe/preferences link."""
    return await status_page(
        request,
        _("This link no longer works"),
        _(
            "It may be old or incomplete. To subscribe, sign up again on the site. "
            "To unsubscribe or manage preferences, use the link in a newer email."
        ),
        status=403,
    )
