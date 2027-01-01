"""The frame around every page for someone who is signed in."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from karu import require_app, services_of
from karu.auth import allows, user
from karu.view import view
from karu.web import Response

from karu_contrib.admin.menu import added_address, groups_of, shortcuts
from karu_contrib.admin.settings import Settings


async def page(template: str, data: Mapping[str, Any], *, status: int = 200) -> Response:
    """Render ``admin::<template>`` with a menu of what the user may see."""
    return await render(f"admin::{template}", data, status=status)


async def render(template: str, data: Mapping[str, Any], *, status: int) -> Response:
    """Render any template that extends ``admin::layout``, with what the layout needs."""
    return view(template, {**data, **await frame()}, status=status)


async def frame() -> dict[str, Any]:
    """Return what the layout needs, such as the menu of what the user may see."""
    app, settings = require_app("karu_admin"), services_of(Settings)
    sections = [one for one in settings.sections.values() if await allows(one.can_view)]
    can_operate = await allows(settings.can_operate)
    added = {name: one for name, one in settings.pages.items() if await allows(one.can_view)}
    groups = groups_of(app, sections, added, can_operate=can_operate)
    return {
        "menu": sections,
        "can_operate": can_operate,
        "added_pages": [
            {"name": name, "label": one.label, "url": added_address(name)}
            for name, one in added.items()
        ],
        "menu_groups": groups,
        "menu_shortcuts": shortcuts(groups),
        "account_name": _account_name(),
    }


def _account_name() -> str:
    """Return what the signed-in user is called, if the app's users have a name or an address."""
    current = user()
    for attribute in ("name", "email"):
        if isinstance(found := getattr(current, attribute, None), str) and found.strip():
            return found
    return ""
