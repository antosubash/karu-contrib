"""The live settings of a module, as rows of the table in ``parts.html``."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from karu.i18n import gettext as _
from karu.settings import Setting, SettingsManager

__all__ = ["SettingRow", "setting_rows"]


@dataclass(frozen=True, slots=True)
class SettingRow:
    """One setting with its value. ``reset_url`` is empty if it has its default."""

    key: str
    label: str
    description: str
    kind: str
    value: Any
    default_text: str
    save_url: str
    reset_url: str


async def setting_rows(
    manager: SettingsManager, keys: Iterable[str], address: Callable[[str, str], str]
) -> list[SettingRow]:
    """Return the rows of these settings. ``address`` gets a route, such as ``settings.update``."""
    overrides = await manager.overrides()
    definitions = manager.definitions_snapshot()
    return [
        SettingRow(
            key=key,
            label=defn.label or key,
            description=defn.description or "",
            kind=defn.kind,
            value=overrides.get(key, defn.default),
            default_text=_default_text(defn),
            save_url=address("settings.update", key),
            reset_url=address("settings.destroy", key) if key in overrides else "",
        )
        for key in keys
        if (defn := definitions.get(key)) is not None
    ]


def _default_text(defn: Setting[Any]) -> str:
    if isinstance(defn.default, bool):
        return _("On") if defn.default else _("Off")
    if defn.default == "":
        return _("Empty")
    return str(defn.default)
