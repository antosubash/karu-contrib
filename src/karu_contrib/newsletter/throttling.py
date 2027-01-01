"""SMTP rate-limiting, batch pacing, and transient 4xx/429 deferral helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass

from karu import require_app

__all__ = [
    "DeliveryLimits",
    "acquire_send_slot",
    "classify_delivery_error",
    "next_retry_delay",
]

_TRANSIENT_CODES = frozenset({421, 429, 450, 451, 452})
_PERMANENT_SMTP_RE = re.compile(r"\b5[0-9]{2}\b")
_TRANSIENT_SMTP_RE = re.compile(
    r"\b(?:421|429|450|451|452)\b|rate[\s_-]?limit|too many|throttl|quota exceeded|"
    r"try again later|temporarily deferred|sending limit",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class DeliveryLimits:
    """Cluster-wide SMTP pacing, quota windows, batch sizing, and transient retry rules.

    All rate windows are enforced through ``app.rate_limiter`` (backed by ``karu.cache``), so
    multiple queue workers share the same provider quota. When a window is exhausted, remaining
    deliveries stay ``queued`` and the job re-queues itself after ``retry_after``.
    """

    per_second: int | None = None
    """Maximum emails per second across all workers (``None`` = unlimited)."""

    per_minute: int | None = None
    """Maximum emails per minute across all workers (``None`` = unlimited)."""

    per_hour: int | None = None
    """Maximum emails per hour across all workers (``None`` = unlimited)."""

    per_day: int | None = None
    """Maximum emails per 24-hour window across all workers (``None`` = unlimited)."""

    batch_size: int = 50
    """Maximum emails sent in a single job execution before yielding back to the queue."""

    batch_pause_seconds: float = 0.0
    """Optional cooldown (in seconds) before scheduling the next batch chunk."""

    delay_between_emails: float = 0.0
    """Optional pacing sleep (in seconds) between consecutive emails in a batch."""

    max_retries: int = 3
    """Total delivery attempts allowed when a provider returns a transient 4xx/429 throttle."""

    retry_backoff: tuple[float, ...] = (60.0, 300.0, 900.0)
    """Backoff delays (in seconds) after each transient deferral."""

    @classmethod
    def conservative(cls) -> DeliveryLimits:
        """Preset for standard transactional SMTP relays with moderate limits."""
        return cls(
            per_minute=20,
            per_hour=200,
            batch_size=25,
            batch_pause_seconds=5.0,
            delay_between_emails=1.0,
            max_retries=4,
        )

    @classmethod
    def strict_smtp(cls) -> DeliveryLimits:
        """Preset for strict shared/mailbox SMTP providers (e.g. 100/hour, 500/day)."""
        return cls(
            per_minute=10,
            per_hour=100,
            per_day=500,
            batch_size=20,
            batch_pause_seconds=10.0,
            delay_between_emails=2.0,
            max_retries=5,
        )

    def validate(self, problems: list[Exception]) -> None:
        for name, val in (
            ("per_second", self.per_second),
            ("per_minute", self.per_minute),
            ("per_hour", self.per_hour),
            ("per_day", self.per_day),
        ):
            if val is not None and val < 1:
                problems.append(ValueError(f"DeliveryLimits.{name} must be >= 1."))
        if self.batch_size < 1 or self.batch_size > 1000:
            problems.append(ValueError("DeliveryLimits.batch_size must be between 1 and 1000."))
        if self.batch_pause_seconds < 0:
            problems.append(ValueError("DeliveryLimits.batch_pause_seconds must be >= 0."))
        if self.delay_between_emails < 0:
            problems.append(ValueError("DeliveryLimits.delay_between_emails must be >= 0."))
        if self.max_retries < 1 or self.max_retries > 20:
            problems.append(ValueError("DeliveryLimits.max_retries must be between 1 and 20."))
        if any(delay < 0 for delay in self.retry_backoff):
            problems.append(ValueError("DeliveryLimits.retry_backoff values must be >= 0."))

    def summary(self) -> str:
        """Return a short human-readable summary of active limits for the Studio UI."""
        parts: list[str] = []
        if self.per_second is not None:
            parts.append(f"{self.per_second}/sec")
        if self.per_minute is not None:
            parts.append(f"{self.per_minute}/min")
        if self.per_hour is not None:
            parts.append(f"{self.per_hour}/hr")
        if self.per_day is not None:
            parts.append(f"{self.per_day}/day")
        parts.append(f"batch {self.batch_size}")
        if self.delay_between_emails > 0:
            parts.append(f"{self.delay_between_emails:g}s pacing")
        return " · ".join(parts)


async def acquire_send_slot(limits: DeliveryLimits) -> float | None:
    """Attempt to reserve one send slot across all configured quota windows.

    Returns ``None`` when sending is permitted, or the number of seconds to wait
    (``retry_after > 0``) when a provider quota window is currently exhausted.
    """
    windows: list[tuple[str, int, float]] = []
    if limits.per_day is not None:
        windows.append(("day", limits.per_day, 86_400.0))
    if limits.per_hour is not None:
        windows.append(("hour", limits.per_hour, 3_600.0))
    if limits.per_minute is not None:
        windows.append(("min", limits.per_minute, 60.0))
    if limits.per_second is not None:
        windows.append(("sec", limits.per_second, 1.0))

    if not windows:
        return None

    limiter = require_app("karu_contrib.newsletter").rate_limiter
    for name, max_attempts, decay in windows:
        quota = await limiter.attempt(f"karu-newsletter-send:{name}", max_attempts, decay)
        if not quota.allowed:
            return max(1.0, float(quota.retry_after))
    return None


def classify_delivery_error(exc: BaseException) -> tuple[bool, float | None]:
    """Return ``(is_transient_throttle, explicit_retry_after_seconds)`` for a mail exception.

    Only explicit transient deferrals (SMTP 421/450/451/452 or HTTP 429 / rate-limit messages)
    are treated as retryable; permanent 5xx errors and ambiguous timeouts are NOT retried to
    prevent double-sending.
    """
    if isinstance(exc, TimeoutError):
        return False, None

    retry_after = _extract_retry_after(exc)

    for attr in ("smtp_code", "code", "status_code"):
        raw_code = getattr(exc, attr, None)
        if isinstance(raw_code, int) and not isinstance(raw_code, bool):
            if raw_code in _TRANSIENT_CODES:
                return True, retry_after
            if 500 <= raw_code <= 599:
                return False, None

    msg = str(exc)
    if _PERMANENT_SMTP_RE.search(msg):
        return False, None
    if _TRANSIENT_SMTP_RE.search(msg):
        return True, retry_after
    return False, None


def _extract_retry_after(exc: BaseException) -> float | None:
    direct = getattr(exc, "retry_after", None)
    if isinstance(direct, (int, float)) and not isinstance(direct, bool) and direct > 0:
        return float(direct)
    headers = getattr(exc, "headers", None)
    if isinstance(headers, dict):
        for key, value in headers.items():
            if str(key).lower() == "retry-after":
                try:
                    parsed = float(str(value).strip())
                    return parsed if parsed > 0 else None
                except ValueError:
                    return None
    return None


def next_retry_delay(
    attempt: int,
    limits: DeliveryLimits,
    explicit_retry_after: float | None = None,
) -> float:
    """Return backoff delay in seconds for ``attempt`` (1-indexed)."""
    if limits.retry_backoff:
        idx = min(max(0, attempt - 1), len(limits.retry_backoff) - 1)
        delay = float(limits.retry_backoff[idx])
    else:
        delay = 60.0
    if explicit_retry_after is not None:
        delay = max(delay, explicit_retry_after)
    return max(1.0, delay)
