"""Safe, sandboxed merge-tag personalization for newsletter subjects and bodies.

Supports ``{{ name }}``, ``{{ first_name }}``, ``{{ email }}``, and optional
``| default("fallback")`` filters without invoking a full template engine on
untrusted user input.
"""

from __future__ import annotations

import html
import re
from collections.abc import Mapping

__all__ = ["render_merge_tags"]

_MERGE_TAG_RE = re.compile(
    r"\{\{\s*(?P<key>[a-zA-Z0-9_.-]+)"
    r"(?:\s*\|\s*default\(\s*(?P<q>['\"])(?P<fallback>[^'\"]*?)(?P=q)\s*\))?"
    r"\s*\}\}"
)


def _lookup_value(
    key: str,
    *,
    name: str,
    email: str,
    custom_fields: Mapping[str, str] | None = None,
) -> str:
    clean_name = name.strip()
    lower = key.lower()
    if lower in ("name", "subscriber.name"):
        return clean_name
    if lower in ("first_name", "subscriber.first_name"):
        return clean_name.split()[0] if clean_name else ""
    if lower in ("email", "subscriber.email"):
        return email.strip()
    if custom_fields:
        field_key = key.removeprefix("subscriber.").removeprefix("custom.")
        val = custom_fields.get(field_key)
        if val is not None:
            return str(val).strip()
    return ""


def render_merge_tags(
    text: str,
    *,
    name: str = "",
    email: str = "",
    custom_fields: Mapping[str, str] | None = None,
    escape_html: bool = False,
) -> str:
    """Replace safe personalization tags in ``text`` for a specific subscriber."""
    if "{{" not in text:
        return text

    def _replace(match: re.Match[str]) -> str:
        key = match.group("key")
        fallback = match.group("fallback") or ""
        value = _lookup_value(key, name=name, email=email, custom_fields=custom_fields)
        resolved = value or fallback
        return html.escape(resolved, quote=True) if escape_html else resolved

    return _MERGE_TAG_RE.sub(_replace, text)
