"""URL, slug, origin, and route parameter helpers for ``karu_contrib.newsletter``."""

from __future__ import annotations

import unicodedata
from urllib.parse import urlparse

from karu import require_app
from karu.db import NotFoundError
from karu.strings import slug
from karu.web import Request

__all__ = [
    "absolute_url",
    "address",
    "clean_slug",
    "comes_from_this_site",
    "login_address",
    "lookup_slug",
    "on_app_url",
    "parse_positive_int64",
    "safe_url",
]

_MAX_INT64 = (1 << 63) - 1
_SAFE_SCHEMES = ("http://", "https://", "mailto:", "tel:", "/", "#")


def clean_slug(raw: str, limit: int = 180) -> str:
    """Return ``raw`` as a URL slug: any script, at most ``limit`` characters."""
    return slug(raw, allow_unicode=True)[:limit].rstrip("-")


def lookup_slug(raw: str) -> str:
    """Return the slug in a request in Unicode NFC form."""
    return unicodedata.normalize("NFC", raw.strip())


def address(route: str, *params: object, **named: object) -> str:
    """Return the path of ``newsletter.<route>``, without the host."""
    return require_app("karu_contrib.newsletter").urls.route_path(
        f"newsletter.{route}", *params, **named
    )


def absolute_url(route: str, *params: object, **named: object) -> str:
    """Return the full URL of ``newsletter.<route>`` including host."""
    return require_app("karu_contrib.newsletter").urls.route(
        f"newsletter.{route}", *params, **named
    )


def login_address() -> str:
    """Return where to send an unauthenticated visitor to the newsletter studio."""
    return address("login")


def parse_positive_int64(request: Request, param: str, not_found_message: str) -> int:
    """Parse a positive 64-bit integer path parameter or raise ``NotFoundError``."""
    try:
        value = request.path_int(param)
    except ValueError as exc:
        raise NotFoundError(not_found_message) from exc
    if value < 1 or value > _MAX_INT64:
        raise NotFoundError(not_found_message)
    return value


def safe_url(raw: str) -> str:
    """Allow safe link schemes (http, https, mailto, tel, relative paths, anchors)."""
    cleaned = raw.strip()
    if not cleaned or any(ord(c) < 32 for c in cleaned):
        return ""
    lower = cleaned.lower()
    if lower.startswith("//"):
        return ""
    if any(lower.startswith(prefix) for prefix in _SAFE_SCHEMES):
        return cleaned
    return ""


def on_app_url(path: str) -> str:
    """Resolve a site-relative ``/path`` against the app's configured ``APP_URL``."""
    if not path.startswith("/"):
        return path
    base = require_app("karu_contrib.newsletter").config.app.url.rstrip("/")
    return f"{base}{path}"


def comes_from_this_site(request: Request) -> bool:
    """Verify same-origin via ``Origin``/``Referer`` headers on public POST forms."""
    host = (request.headers.get("host") or "").strip().lower()
    origin = (request.headers.get("origin") or "").strip()
    referer = (request.headers.get("referer") or "").strip()
    source = origin or referer
    if not source:
        return True
    parsed = urlparse(source)
    if not parsed.netloc:
        return False
    source_host = parsed.netloc.lower()
    if host and source_host == host:
        return True
    app_host = urlparse(request.app.config.app.url).netloc.lower()
    return bool(app_host and source_host == app_host)
