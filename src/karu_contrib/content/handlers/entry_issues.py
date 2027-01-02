"""Create a draft newsletter issue in ``karu_contrib.newsletter`` from a content entry."""

from __future__ import annotations

from karu import db
from karu.auth import user
from karu.db import NotFoundError
from karu.i18n import gettext as _
from karu.web import Request, Response, abort, redirect

from karu_contrib.content.models import ContentEntry
from karu_contrib.content.newsletter_bridge import create_issue_from_entry, newsletter_available
from karu_contrib.content.urls import parse_positive_int64


async def store(request: Request) -> Response:
    """Generate a draft newsletter issue from ``entry`` and open it in Newsletter Studio."""
    if not newsletter_available(request.app):
        abort(404, _("Newsletter is disabled."))
    entry_id = parse_positive_int64(request, "entry", _("Entry not found."))
    async with db.session(read_only=True) as session:
        entry = await session.get(ContentEntry, entry_id)
        if entry is None:
            raise NotFoundError(_("Entry not found."))
    current = user()
    actor_id = str(current.auth_id()) if current is not None else None
    _issue, edit_url = await create_issue_from_entry(entry, author_id=actor_id)
    return redirect(edit_url, status=303)
