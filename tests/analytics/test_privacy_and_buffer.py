"""Unit tests for privacy hashing, user-agent parsing, referrer extraction, and buffering."""

from __future__ import annotations

from datetime import UTC, datetime

from karu_contrib.analytics.buffer import AnalyticsBuffer, OperationEvent, PageVisitEvent
from karu_contrib.analytics.privacy import (
    extract_primary_locale,
    extract_referrer_host,
    parse_user_agent,
    sanitize_text,
    user_hash,
    visitor_hash,
)


def test_parse_user_agent_devices_browsers_and_bots() -> None:
    assert parse_user_agent(
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
    ) == ("Mobile", "Safari", "iOS", False)

    assert parse_user_agent(
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36 Edg/125.0.0.0"
    ) == ("Desktop", "Edge", "Windows", False)

    assert parse_user_agent(
        "Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1"
    ) == ("Tablet", "Safari", "iOS", False)

    _, _, _, is_bot = parse_user_agent(
        "Mozilla/5.0 (compatible; Googlebot/2.1; +http://google.com)"
    )
    assert is_bot is True


def test_extract_referrer_host_strips_paths_and_self_referrals() -> None:
    assert extract_referrer_host("https://News.YCombinator.com/item?id=123", "example.com") == (
        "news.ycombinator.com"
    )
    assert extract_referrer_host("https://example.com/pricing?ref=nav", "example.com:8000") == ""
    assert extract_referrer_host("javascript:alert(1)", "example.com") == ""
    assert extract_referrer_host("", "example.com") == ""


def test_extract_primary_locale() -> None:
    assert extract_primary_locale("de-AT,de;q=0.9,en;q=0.8") == "de-at"
    assert extract_primary_locale("en-US") == "en-us"
    assert extract_primary_locale("invalid locale!!") == ""


def test_sanitize_text_strips_nuls_and_truncates() -> None:
    assert sanitize_text("hello\x00world\n\t", max_bytes=20) == "helloworld"
    assert len(sanitize_text("a" * 600, max_bytes=100).encode("utf-8")) <= 100


def test_daily_hashes_rotate_by_day() -> None:
    h1 = visitor_hash("2027-01-01", "203.0.113.10", "Mozilla/5.0", "example.com")
    h2 = visitor_hash("2027-01-01", "203.0.113.10", "Mozilla/5.0", "example.com")
    h3 = visitor_hash("2027-01-02", "203.0.113.10", "Mozilla/5.0", "example.com")
    assert h1 == h2
    assert h1 != h3
    assert "203.0.113.10" not in h1

    u1 = user_hash("user-42")
    u2 = user_hash("user-42")
    u3 = user_hash("user-99")
    assert u1 == u2
    assert u1 != u3
    assert "user-42" not in u1


def test_buffer_drops_gracefully_when_full() -> None:
    buf = AnalyticsBuffer(max_size=100)
    ts = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
    for i in range(105):
        buf.enqueue_page(
            PageVisitEvent(
                occurred_at=ts,
                path=f"/p/{i}",
                route="/p/{id}",
                visitor_hash="v1",
                duration_ms=10.0,
            )
        )
    assert buf.pending_count == 100
    assert buf.dropped == 5

    for i in range(102):
        buf.enqueue_operation(OperationEvent(occurred_at=ts, category="custom", name=f"op.{i}"))
    assert buf.pending_count == 200
    assert buf.dropped == 7
