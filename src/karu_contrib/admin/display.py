"""How the panel writes the values of a model."""

from __future__ import annotations

from datetime import date, datetime, time
from enum import Enum
from typing import Any
from urllib.parse import unquote

from karu import jsonlib
from karu.i18n import format_date, format_datetime, format_time, ngettext
from karu.i18n import gettext as _

_SHORT = 80


def text_of(value: Any) -> str:
    """Return a value as text for people, in the language of the page. ``None`` is empty."""
    match value:
        case None:
            return ""
        case bool():
            return _("Yes") if value else _("No")
        case Enum():
            return str(value.value)
        case datetime():  # before date, which it is too
            return format_datetime(value)
        case date():
            return format_date(value)
        case time():
            return format_time(value)
        case dict() | list():
            return jsonlib.dumps(value)
        case bytes():
            return ngettext("{n} byte", "{n} bytes", len(value))
        case _:
            return str(value)


def key_text(value: object) -> str:
    """Return a key as addresses have it. ``key_from()`` reads it back."""
    text = str(value.value if isinstance(value, Enum) else value)
    # Servers and browsers take slashes, and names of dots only, as parts of the path.
    text = text.replace("%", "%25").replace("/", "%2F")
    return text if text.strip(".") else text.replace(".", "%2E")


def key_from(text: str) -> str:
    return unquote(text)


def shortened(text: str) -> str:
    """Return the start of a text on one line, for a list."""
    line = " ".join(text[: _SHORT * 4].split())
    return line if len(line) <= _SHORT else f"{line[: _SHORT - 1]}…"


def how_long(since: datetime, current: datetime | None = None) -> str:
    """Return a short localized duration between ``since`` and ``current`` (or ``now()``)."""
    from karu.dates import now

    now_at = now() if current is None else current
    seconds = max(0, int((now_at - since).total_seconds()))
    if seconds < 60:
        return _("less than a minute")
    minutes = seconds // 60
    if minutes < 60:
        return ngettext("{n} minute", "{n} minutes", minutes)
    hours = minutes // 60
    if hours < 24:
        return ngettext("{n} hour", "{n} hours", hours)
    days = hours // 24
    return ngettext("{n} day", "{n} days", days)


def since_text(since: datetime | None, current: datetime | None = None) -> str:
    """Return a localized ``For ..., since ...`` line for a problem, or ``""``."""
    if since is None:
        return ""
    return _("For {duration}, since {when}", duration=how_long(since, current), when=text_of(since))
