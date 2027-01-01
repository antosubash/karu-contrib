"""Tests for SMTP DeliveryLimits, cluster-wide quotas, batch pacing, and 4xx/429 retries."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from karu import App, Options, StartupError, dates, db
from karu.auth import ModelUsers
from karu.config import read_testing_env
from karu.testing import MailFake, TestClient
from newsletter_app import USER_MIGRATION, User, build_options

from karu_contrib.newsletter import (
    DeliveryLimits,
    NewsletterDelivery,
    NewsletterIssue,
    NewsletterPackage,
    anyone,
    create_issue,
    dispatch_issue,
    issue_metrics,
    send_newsletter_issue,
    subscribe,
)
from karu_contrib.newsletter.throttling import classify_delivery_error, next_retry_delay


class _SMTPTransientError(Exception):
    def __init__(self, msg: str, *, smtp_code: int = 421, retry_after: float | None = None) -> None:
        super().__init__(msg)
        self.smtp_code = smtp_code
        self.retry_after = retry_after


class _SMTPPermanentError(Exception):
    def __init__(self, msg: str, *, smtp_code: int = 550) -> None:
        super().__init__(msg)
        self.smtp_code = smtp_code


def test_delivery_limits_validation_and_presets() -> None:
    assert "20/min" in DeliveryLimits.conservative().summary()
    assert "500/day" in DeliveryLimits.strict_smtp().summary()

    for bad in (
        DeliveryLimits(per_second=0),
        DeliveryLimits(per_minute=0),
        DeliveryLimits(per_hour=-1),
        DeliveryLimits(per_day=0),
        DeliveryLimits(batch_size=0),
        DeliveryLimits(batch_pause_seconds=-1.0),
        DeliveryLimits(delay_between_emails=-0.5),
        DeliveryLimits(max_retries=0),
        DeliveryLimits(retry_backoff=(-5.0,)),
    ):
        with pytest.raises(StartupError):
            App(
                Options(
                    env=read_testing_env({"DB_CONNECTION": "sqlite", "DB_DATABASE": ":memory:"}),
                    packages=(NewsletterPackage(delivery_limits=bad),),
                    users=ModelUsers(User),
                    migrations=(USER_MIGRATION,),
                )
            )


def test_classify_delivery_error_distinguishes_transient_and_permanent() -> None:
    assert classify_delivery_error(_SMTPTransientError("421 Try again", smtp_code=421)) == (
        True,
        None,
    )
    assert classify_delivery_error(
        _SMTPTransientError("429 Rate limit", smtp_code=429, retry_after=90.0)
    ) == (True, 90.0)
    assert classify_delivery_error(RuntimeError("450 4.7.1 Too many messages")) == (True, None)
    assert classify_delivery_error(_SMTPPermanentError("550 User unknown")) == (False, None)
    assert classify_delivery_error(RuntimeError("554 Message rejected")) == (False, None)
    assert classify_delivery_error(TimeoutError("Timed out")) == (False, None)

    limits = DeliveryLimits(retry_backoff=(30.0, 120.0))
    assert next_retry_delay(1, limits) == 30.0
    assert next_retry_delay(2, limits) == 120.0
    assert next_retry_delay(1, limits, explicit_retry_after=90.0) == 90.0


async def test_per_minute_quota_pauses_delivery_without_failing_recipients() -> None:
    pkg = NewsletterPackage(
        can_edit=anyone,
        require_double_opt_in=False,
        subscribe_throttle=None,
        delivery_limits=DeliveryLimits(per_minute=2, batch_size=10),
    )
    app = App(build_options(pkg=pkg))
    async with TestClient(app):
        await app.migrator().run()
        with MailFake(app.mail) as mail_fake:
            async with app.scope():
                for i in range(4):
                    await subscribe(f"user{i}@example.com", f"User {i}")
                issue = await create_issue(subject="Quota Test", body_markdown="Hello!")
                queued = await dispatch_issue(issue.id)
                assert queued == 4

                # Only 2 were sent within the 2/min quota; the other 2 stay queued (not failed!)
                assert len(mail_fake.sent_messages()) == 2
                metrics = await issue_metrics(issue.id)
                assert metrics.sent_count == 2
                assert metrics.queued_count == 2
                assert metrics.failed_count == 0
                async with db.session(read_only=True) as session:
                    refreshed = await session.get(NewsletterIssue, issue.id)
                    assert refreshed is not None
                    assert refreshed.status == "sending"


async def test_transient_421_defers_and_retries_while_550_fails_immediately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pkg = NewsletterPackage(
        can_edit=anyone,
        require_double_opt_in=False,
        subscribe_throttle=None,
        delivery_limits=DeliveryLimits(max_retries=3, retry_backoff=(10.0, 20.0)),
    )
    app = App(build_options(pkg=pkg))
    async with TestClient(app):
        await app.migrator().run()
        calls: dict[str, int] = {}

        class _FlakyPending:
            def __init__(self, recipient: str) -> None:
                self._recipient = recipient

            async def send(self, _mail: Any) -> None:
                calls[self._recipient] = calls.get(self._recipient, 0) + 1
                if self._recipient == "perm@example.com":
                    raise _SMTPPermanentError("550 Mailbox unavailable", smtp_code=550)
                if self._recipient == "temp@example.com" and calls[self._recipient] == 1:
                    raise _SMTPTransientError(
                        "421 4.7.0 Too many messages", smtp_code=421, retry_after=15.0
                    )

        monkeypatch.setattr(app.mail, "to", lambda addr: _FlakyPending(str(addr)))

        async with app.scope():
            await subscribe("temp@example.com", "Temp")
            await subscribe("perm@example.com", "Perm")
            issue = await create_issue(subject="Retry Test", body_markdown="Hello!")
            await dispatch_issue(issue.id)

            # After first pass: perm failed permanently, temp deferred for retry
            async with db.session(read_only=True) as session:
                rows = {
                    d.email: d
                    for d in (
                        await session.scalars(
                            sa.select(NewsletterDelivery).where(
                                NewsletterDelivery.issue_id == issue.id
                            )
                        )
                    ).all()
                }
                assert rows["perm@example.com"].status == "failed"
                assert rows["perm@example.com"].attempts == 1
                assert rows["temp@example.com"].status == "queued"
                assert rows["temp@example.com"].attempts == 1
                assert rows["temp@example.com"].next_attempt_at is not None

            # Simulate cooldown elapsed by moving next_attempt_at into the past
            async with db.session() as session:
                await session.execute(
                    sa.update(NewsletterDelivery)
                    .where(NewsletterDelivery.email == "temp@example.com")
                    .values(next_attempt_at=dates.now() - timedelta(seconds=1))
                )
                await session.flush()

            # Second pass delivers temp@example.com and completes the issue
            await app.queue.dispatch(send_newsletter_issue(issue_id=issue.id))
            async with db.session(read_only=True) as session:
                refreshed = await session.get(NewsletterIssue, issue.id)
                assert refreshed is not None
                assert refreshed.status == "sent"
                assert refreshed.sent_count == 1
                assert refreshed.failed_count == 1
                temp_row = (
                    await session.scalars(
                        sa.select(NewsletterDelivery).where(
                            NewsletterDelivery.email == "temp@example.com"
                        )
                    )
                ).one()
                assert temp_row.status == "sent"
                assert temp_row.attempts == 2
