"""Optional ``karu_contrib.admin`` integration: ``AdminPackage(pages=newsletter_admin_pages())``.

This is the only module in ``karu_contrib.newsletter`` that imports ``karu_contrib.admin``.
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from karu import db, services_of
from karu.auth import Ability
from karu.i18n import gettext_noop
from karu.routing import Router
from karu.web import Request, Response, html

try:
    from karu_contrib.admin import AdminPages, page
except ModuleNotFoundError as exc:
    if exc.name != "karu_contrib.admin":
        raise
    raise ImportError(
        "karu_contrib.newsletter.admin adds pages to the admin panel, which isn't installed: "
        'uv add "karu-contrib[admin]"'
    ) from exc

from karu_contrib.newsletter.engine import count_confirmed
from karu_contrib.newsletter.models import NewsletterIssue, NewsletterList, Subscriber
from karu_contrib.newsletter.rules import Rule
from karu_contrib.newsletter.settings import Settings

__all__ = ["newsletter_admin_pages"]


async def _admin_newsletter_index(request: Request) -> Response:
    del request
    try:
        settings = services_of(Settings)
    except LookupError:
        return html(
            "<p>NewsletterPackage is not registered in Options(packages=...).</p>",
            status=200,
        )

    confirmed = await count_confirmed()
    async with db.session(read_only=True) as session:
        total_subscribers = int(
            (await session.scalar(sa.select(sa.func.count(Subscriber.id)))) or 0
        )
        total_lists = int((await session.scalar(sa.select(sa.func.count(NewsletterList.id)))) or 0)
        sent_issues = int(
            (
                await session.scalar(
                    sa.select(sa.func.count(NewsletterIssue.id)).where(
                        NewsletterIssue.status == "sent"
                    )
                )
            )
            or 0
        )
        recent_issues = list(
            (
                await session.scalars(
                    sa.select(NewsletterIssue).order_by(NewsletterIssue.updated_at.desc()).limit(5)
                )
            ).all()
        )

    return await page(
        "newsletter::admin_summary",
        {
            "editor_path": settings.editor_path,
            "public_path": settings.public_path,
            "confirmed_count": confirmed,
            "total_subscribers": total_subscribers,
            "total_lists": total_lists,
            "sent_issues": sent_issues,
            "recent_issues": recent_issues,
        },
    )


def _newsletter_admin_routes(router: Router) -> None:
    router.get("/", _admin_newsletter_index).name("index")


def newsletter_admin_pages(
    *,
    name: str = "newsletter",
    label: str = gettext_noop("Newsletter"),
    can_view: Rule | Ability[Any] | None = None,
) -> tuple[AdminPages, ...]:
    """Return an ``AdminPages`` tuple linking the admin panel to ``karu_contrib.newsletter``."""
    return (
        AdminPages(
            name=name,
            label=label,
            routes=_newsletter_admin_routes,
            can_view=can_view,
            icon="mail",
        ),
    )
