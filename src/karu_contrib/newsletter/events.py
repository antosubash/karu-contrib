"""Domain events dispatched by ``karu_contrib.newsletter``."""

from __future__ import annotations

from dataclasses import dataclass

from karu import require_app


@dataclass(frozen=True, slots=True)
class SubscriberConfirmed:
    """Dispatched when a newsletter subscriber completes confirmation."""

    subscriber_id: int
    email: str


@dataclass(frozen=True, slots=True)
class SubscriberUnsubscribed:
    """Dispatched when a newsletter subscriber unsubscribes."""

    subscriber_id: int
    email: str


@dataclass(frozen=True, slots=True)
class SubscriberSuppressed:
    """Dispatched when a subscriber is suppressed due to a hard bounce or complaint."""

    subscriber_id: int
    email: str
    kind: str  # "bounced" | "complained"
    reason: str


@dataclass(frozen=True, slots=True)
class SubscriberPreferencesUpdated:
    """Dispatched when a subscriber updates their profile or list preferences."""

    subscriber_id: int
    email: str
    list_ids: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class NewsletterSent:
    """Dispatched when a newsletter issue finishes delivery."""

    issue_id: int
    subject: str
    sent_count: int
    failed_count: int


@dataclass(frozen=True, slots=True)
class NewsletterOpened:
    """Dispatched when a subscriber opens a tracked newsletter email."""

    issue_id: int
    delivery_id: int
    subscriber_id: int
    first_open: bool


@dataclass(frozen=True, slots=True)
class NewsletterClicked:
    """Dispatched when a subscriber clicks a tracked link in a newsletter email."""

    issue_id: int
    delivery_id: int
    subscriber_id: int
    url: str
    first_click: bool


async def emit(event: object) -> None:
    """Dispatch ``event`` through the active Karu application's event bus."""
    await require_app("karu_contrib.newsletter").events.dispatch(event)
