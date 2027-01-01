"""Authentication and authorization middleware for the visual page builder."""

from __future__ import annotations

from karu import services_of
from karu.auth import Authenticatable, authorize, set_current_user
from karu.middleware import Next
from karu.view import share
from karu.web import Request, Response

from karu_contrib.pages.menu import menu_groups, menu_shortcuts
from karu_contrib.pages.settings import Settings
from karu_contrib.pages.urls import admin_path, studio_path


async def signed_in_user(request: Request) -> Authenticatable | None:
    """Return the signed-in user from the app's ``Options(users=...)``, or ``None``."""
    if request.app.users is None:
        set_current_user(None)
        return None
    current = await request.app.session_guard.authenticate_request(request)
    if current is None:
        set_current_user(None)
    return current


class RequireEditorAccess:
    """Ask ``PagesPackage(can_edit=...)`` on every builder request, answering 403 otherwise."""

    async def handle(self, request: Request, next: Next) -> Response:
        await authorize(services_of(Settings).can_edit)
        groups = menu_groups(
            request.app, studio_url=studio_path(request), admin_url=admin_path(request)
        )
        share("menu_groups", groups)
        share("menu_shortcuts", menu_shortcuts(groups))
        return await next(request)
