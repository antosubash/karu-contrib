"""Bounce and spam-complaint suppression for ``karu_contrib.newsletter``."""

from __future__ import annotations

import re

import sqlalchemy as sa
from karu import dates, db

from karu_contrib.newsletter.events import SubscriberSuppressed, emit
from karu_contrib.newsletter.models import Subscriber

__all__ = [
    "is_hard_bounce_error",
    "record_bounce",
    "record_complaint",
    "suppress_subscriber",
]

_HARD_BOUNCE_CODES = {550, 551, 552, 553, 554}
_HARD_BOUNCE_RE = re.compile(
    r"\b(550|551|552|553|554)\b|\b5\.1\.[123]\b|user unknown|no such user|mailbox unavailable|"
    r"address rejected|does not exist|invalid recipient",
    re.IGNORECASE,
)


def is_hard_bounce_error(exc: BaseException) -> bool:
    """Return True when an SMTP error clearly indicates a permanent recipient hard bounce."""
    code = getattr(exc, "smtp_code", None) or getattr(exc, "code", None)
    if isinstance(code, int) and code in _HARD_BOUNCE_CODES:
        return True
    return bool(_HARD_BOUNCE_RE.search(str(exc)))


async def suppress_subscriber(
    email: str,
    *,
    kind: str = "bounced",
    reason: str = "",
) -> Subscriber | None:
    """Mark ``email`` as ``bounced`` or ``complained`` so future issues never mail it again."""
    from karu_contrib.newsletter.engine import clean_address

    if kind not in ("bounced", "complained"):
        raise ValueError(f"Suppression kind must be 'bounced' or 'complained', got {kind!r}.")
    clean = clean_address(email)
    now = dates.now()
    clean_reason = reason.replace("\x00", "").strip()[:255]

    async with db.session() as session:
        sub = (
            await session.scalars(
                sa.select(Subscriber).where(Subscriber.email == clean).with_for_update()
            )
        ).first()
        if sub is None:
            return None
        sub.status = kind
        sub.suppressed_at = now
        sub.suppression_reason = clean_reason or kind
        await session.flush()
        await session.refresh(sub)

    await emit(
        SubscriberSuppressed(
            subscriber_id=sub.id,
            email=sub.email,
            kind=kind,
            reason=sub.suppression_reason,
        )
    )
    return sub


async def record_bounce(email: str, *, reason: str = "Hard bounce") -> Subscriber | None:
    """Suppress ``email`` after a hard SMTP bounce."""
    return await suppress_subscriber(email, kind="bounced", reason=reason)


async def record_complaint(email: str, *, reason: str = "Spam complaint") -> Subscriber | None:
    """Suppress ``email`` after a spam/abuse complaint."""
    return await suppress_subscriber(email, kind="complained", reason=reason)
