"""Privacy-first hashing, user-agent classification, and input sanitization for analytics."""

from __future__ import annotations

import hashlib
import hmac
import re
from functools import lru_cache
from urllib.parse import urlparse

from karu import crypt

__all__ = [
    "extract_primary_locale",
    "extract_referrer_host",
    "is_bot_user_agent",
    "key_hash_of",
    "parse_user_agent",
    "sanitize_text",
    "user_hash",
    "visitor_hash",
]

_BOT_RE = re.compile(
    r"bot|crawl|spider|slurp|mediapartners|bingpreview|facebookexternalhit|"
    r"twitterbot|linkedinbot|whatsapp|telegrambot|discordbot|slackbot|"
    r"headlesschrome|phantomjs|puppeteer|playwright|lighthouse|pagespeed|"
    r"pingdom|uptimerobot|statuscake|datadog|newrelic|curl/|wget/|python-requests|"
    r"httpx/|aiohttp/|go-http-client|java/|apache-httpclient|okhttp",
    re.IGNORECASE,
)

_LOCALE_RE = re.compile(r"^[a-z]{2,3}(?:-[a-z0-9]{2,4})?$", re.IGNORECASE)


def sanitize_text(value: str, *, max_bytes: int = 500) -> str:
    """Strip NUL bytes / control characters and truncate safely to ``max_bytes`` UTF-8 bytes."""
    cleaned = value.replace("\0", "").strip()
    cleaned = "".join(ch if ch >= " " else " " for ch in cleaned)
    encoded = cleaned.encode("utf-8", "replace")
    if len(encoded) <= max_bytes:
        return encoded.decode("utf-8", "replace")
    return encoded[:max_bytes].decode("utf-8", "ignore")


def key_hash_of(*parts: str) -> str:
    """Return a deterministic SHA-256 hex digest for rollup primary keys."""
    payload = "\x1f".join(parts).encode("utf-8", "replace")
    return hashlib.sha256(payload).hexdigest()


def _hmac_digest(domain: str, message: str) -> str:
    try:
        key = crypt.current().sign_keys(domain=domain)[0]
    except Exception:
        return hashlib.sha256(f"{domain}:{message}".encode("utf-8", "replace")).hexdigest()
    return hmac.new(key, message.encode("utf-8", "replace"), hashlib.sha256).hexdigest()


def visitor_hash(day: str, ip_network: str, user_agent: str, host: str) -> str:
    """Compute a cookieless daily-rotating visitor digest without storing raw IPs."""
    return _hmac_digest("analytics:visitor", f"{day}|{ip_network}|{user_agent}|{host}")


def user_hash(user_id: str) -> str:
    """Compute a domain-separated authenticated user digest for exact DAU/WAU/MAU."""
    return _hmac_digest("analytics:user", user_id)


def is_bot_user_agent(user_agent: str) -> bool:
    """Return True if ``user_agent`` looks like a known crawler or automated bot."""
    if not user_agent or not user_agent.strip():
        return False
    return _BOT_RE.search(user_agent) is not None


@lru_cache(maxsize=512)
def parse_user_agent(user_agent: str) -> tuple[str, str, str, bool]:
    """Classify ``user_agent`` into ``(device, browser, os_name, is_bot)``."""
    ua = user_agent or ""
    low = ua.lower()
    bot = is_bot_user_agent(ua)

    if "ipad" in low or "tablet" in low or ("android" in low and "mobile" not in low):
        device = "Tablet"
    elif "mobile" in low or "iphone" in low or "ipod" in low or "android" in low:
        device = "Mobile"
    else:
        device = "Desktop"

    if "edg/" in low or "edge/" in low:
        browser = "Edge"
    elif "opr/" in low or "opera" in low:
        browser = "Opera"
    elif "firefox/" in low or "fxios/" in low:
        browser = "Firefox"
    elif "chrome/" in low or "crios/" in low:
        browser = "Chrome"
    elif "safari/" in low:
        browser = "Safari"
    else:
        browser = "Other"

    if "iphone" in low or "ipad" in low or "ipod" in low:
        os_name = "iOS"
    elif "android" in low:
        os_name = "Android"
    elif "windows" in low:
        os_name = "Windows"
    elif "mac os x" in low or "macintosh" in low:
        os_name = "macOS"
    elif "linux" in low:
        os_name = "Linux"
    else:
        os_name = "Other"

    return device, browser, os_name, bot


def extract_referrer_host(referer: str, own_host: str = "") -> str:
    """Return the cleaned external referrer hostname, or ``""`` for direct/self referrals."""
    if not referer:
        return ""
    try:
        parsed = urlparse(referer.strip())
    except ValueError:
        return ""
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ""
    ref_host = parsed.hostname.lower().strip(".")
    if not ref_host:
        return ""
    own = own_host.lower().split(":", 1)[0].strip(".")
    if own and ref_host == own:
        return ""
    return sanitize_text(ref_host, max_bytes=255)


def extract_primary_locale(accept_language: str) -> str:
    """Extract the primary language tag from an ``Accept-Language`` header."""
    if not accept_language:
        return ""
    first = accept_language.split(",", 1)[0].split(";", 1)[0].strip()
    if not first or not _LOCALE_RE.match(first):
        return ""
    return first.lower()
