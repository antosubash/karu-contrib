"""HMAC-signed open and click tracking for ``karu_contrib.newsletter``.

Tokens are signed with ``APP_KEY`` (and verified against ``APP_PREVIOUS_KEYS``) so attackers
cannot forge open/click metrics or abuse the click redirect endpoint as an open redirect.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import re
import secrets
from collections.abc import Collection
from urllib.parse import urlparse

import sqlalchemy as sa
from karu import dates, db, require_app

from karu_contrib.newsletter.events import NewsletterClicked, NewsletterOpened, emit
from karu_contrib.newsletter.models import NewsletterClick, NewsletterDelivery, NewsletterIssue
from karu_contrib.newsletter.urls import absolute_url

__all__ = [
    "PIXEL_GIF",
    "click_token",
    "click_tracking_url",
    "inject_tracking",
    "open_token",
    "open_tracking_url",
    "record_click",
    "record_open",
    "verify_click_token",
    "verify_open_token",
]

# 1x1 transparent GIF (43 bytes)
PIXEL_GIF: bytes = (
    b"GIF89a\x01\x00\x01\x00\x80\x00\x00\xff\xff\xff\x00\x00\x00!"
    b"\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00"
    b"\x00\x02\x02D\x01\x00;"
)

_HREF_RE = re.compile(r'(<a\b[^>]*?\bhref=)(["\'])([^"\']+)\2', re.IGNORECASE)
_MAX_TRACKED_URL_LEN = 2000


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(token: str) -> bytes | None:
    try:
        padded = token + "=" * (-len(token) % 4)
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except Exception:
        return None


def _sign(secret: str, purpose: str, payload: str) -> str:
    msg = f"karu-newsletter:{purpose}:{payload}".encode()
    return _b64e(hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).digest()[:16])


def _app_keys() -> tuple[str, ...]:
    app = require_app("karu_contrib.newsletter")
    return tuple(k.get_secret_value() for k in (app.config.app.key, *app.config.app.previous_keys))


def _is_trackable_http_url(url: str) -> bool:
    if not url or len(url) > _MAX_TRACKED_URL_LEN:
        return False
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def open_token(delivery_id: int) -> str:
    """Return a signed token identifying ``delivery_id`` for open tracking."""
    payload = str(delivery_id)
    sig = _sign(_app_keys()[0], "open", payload)
    return f"{payload}.{sig}"


def verify_open_token(token: str) -> int | None:
    """Verify an open-tracking token and return ``delivery_id``, or ``None`` if invalid."""
    if "." not in token:
        return None
    payload, sig = token.split(".", 1)
    if not payload.isascii() or not payload.isdigit():
        return None
    if not any(secrets.compare_digest(_sign(k, "open", payload), sig) for k in _app_keys()):
        return None
    delivery_id = int(payload)
    return delivery_id if delivery_id > 0 else None


def click_token(delivery_id: int, url: str) -> str:
    """Return a signed token encoding ``(delivery_id, url)`` for click tracking."""
    raw = json.dumps([delivery_id, url], separators=(",", ":")).encode("utf-8")
    payload = _b64e(raw)
    sig = _sign(_app_keys()[0], "click", payload)
    return f"{payload}.{sig}"


def verify_click_token(token: str) -> tuple[int, str] | None:
    """Verify a click-tracking token and return ``(delivery_id, url)``, or ``None``."""
    if "." not in token:
        return None
    payload, sig = token.split(".", 1)
    if not payload or not sig:
        return None
    if not any(secrets.compare_digest(_sign(k, "click", payload), sig) for k in _app_keys()):
        return None
    raw = _b64d(payload)
    if raw is None:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return None
    if (
        not isinstance(data, list)
        or len(data) != 2
        or not isinstance(data[0], int)
        or isinstance(data[0], bool)
        or data[0] < 1
        or not isinstance(data[1], str)
    ):
        return None
    if not _is_trackable_http_url(data[1]):
        return None
    return data[0], data[1]


def open_tracking_url(delivery_id: int) -> str:
    """Build the absolute URL for a delivery's open-tracking pixel."""
    return absolute_url("public.track_open", open_token(delivery_id))


def click_tracking_url(delivery_id: int, url: str) -> str:
    """Build the absolute URL for a delivery's click-tracking redirect."""
    return absolute_url("public.track_click", click_token(delivery_id, url))


def inject_tracking(
    body_html: str,
    delivery_id: int,
    *,
    track_opens: bool,
    track_clicks: bool,
    exclude_urls: Collection[str] = (),
) -> str:
    """Rewrite trackable links and/or append an open pixel to ``body_html``."""
    excluded = set(exclude_urls)
    result = body_html

    if track_clicks:

        def _rewrite(match: re.Match[str]) -> str:
            prefix, quote, raw_href = match.group(1), match.group(2), match.group(3)
            unescaped = html.unescape(raw_href)
            if unescaped in excluded or not _is_trackable_http_url(unescaped):
                return match.group(0)
            tracked = click_tracking_url(delivery_id, unescaped)
            return f"{prefix}{quote}{html.escape(tracked, quote=True)}{quote}"

        result = _HREF_RE.sub(_rewrite, result)

    if track_opens:
        pixel = html.escape(open_tracking_url(delivery_id), quote=True)
        img = (
            f'<img src="{pixel}" alt="" width="1" height="1" '
            'style="display:block;width:1px;height:1px;border:0;opacity:0;">'
        )
        result = f"{result}\n{img}"

    return result


async def record_open(delivery_id: int) -> bool:
    """Record an open event for ``delivery_id`` and increment issue counters."""
    now = dates.now()
    event: NewsletterOpened | None = None
    async with db.session() as session:
        delivery = await session.get(NewsletterDelivery, delivery_id, with_for_update=True)
        if delivery is None:
            return False
        first_open = delivery.opened_at is None
        if first_open:
            delivery.opened_at = now
        delivery.open_count = int(delivery.open_count or 0) + 1

        issue_updates: dict[str, object] = {
            "open_count": NewsletterIssue.open_count + 1,
        }
        if first_open:
            issue_updates["unique_open_count"] = NewsletterIssue.unique_open_count + 1
        await session.execute(
            sa.update(NewsletterIssue)
            .where(NewsletterIssue.id == delivery.issue_id)
            .values(**issue_updates)
        )
        await session.flush()
        event = NewsletterOpened(
            issue_id=delivery.issue_id,
            delivery_id=delivery.id,
            subscriber_id=delivery.subscriber_id,
            first_open=first_open,
        )

    if event is not None:
        await emit(event)
    return True


async def record_click(delivery_id: int, url: str) -> bool:
    """Record a click event for ``(delivery_id, url)`` and increment issue counters."""
    now = dates.now()
    event: NewsletterClicked | None = None
    async with db.session() as session:
        delivery = await session.get(NewsletterDelivery, delivery_id, with_for_update=True)
        if delivery is None:
            return False
        first_click = delivery.clicked_at is None
        if first_click:
            delivery.clicked_at = now
        delivery.click_count = int(delivery.click_count or 0) + 1
        session.add(
            NewsletterClick(
                delivery_id=delivery.id,
                issue_id=delivery.issue_id,
                url=url[:_MAX_TRACKED_URL_LEN],
                clicked_at=now,
            )
        )

        issue_updates: dict[str, object] = {
            "click_count": NewsletterIssue.click_count + 1,
        }
        if first_click:
            issue_updates["unique_click_count"] = NewsletterIssue.unique_click_count + 1
        await session.execute(
            sa.update(NewsletterIssue)
            .where(NewsletterIssue.id == delivery.issue_id)
            .values(**issue_updates)
        )
        await session.flush()
        event = NewsletterClicked(
            issue_id=delivery.issue_id,
            delivery_id=delivery.id,
            subscriber_id=delivery.subscriber_id,
            url=url,
            first_click=first_click,
        )

    if event is not None:
        await emit(event)
    return True
