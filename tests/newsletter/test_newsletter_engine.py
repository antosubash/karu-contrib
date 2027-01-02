"""Core newsletter engine tests: double opt-in, lists, preferences, scheduling, delivery."""

from __future__ import annotations

from datetime import timedelta

import sqlalchemy as sa
from karu import App, dates, db
from karu.testing import MailFake, TestClient
from newsletter_app import build_options, sample_lists

from karu_contrib.newsletter import (
    NewsletterDelivery,
    NewsletterIssue,
    NewsletterList,
    NewsletterPackage,
    Subscriber,
    anyone,
    confirm_subscriber,
    count_confirmed,
    create_issue,
    dispatch_issue,
    preferences_url,
    run_scheduled_issues,
    schedule_issue,
    send_test_issue,
    subscribe,
    subscriber_list_ids,
    unschedule_issue,
    unsubscribe_url,
)
from karu_contrib.newsletter.engine import CONFIRM_MAILS_PER_DAY


async def test_double_opt_in_confirm_unsubscribe_and_anti_enumeration() -> None:
    app = App(build_options())
    async with TestClient(app) as client:
        await app.migrator().run()
        with MailFake(app.mail) as mail_fake:
            # Public signup returns generic "Check your inbox"
            resp = await client.post(
                "/newsletter/subscribe",
                data={"email": "Alice@Example.com", "name": "Alice"},
            )
            assert resp.status_code == 200
            assert "Check your inbox" in resp.text
            await app.wait_background()

            # Confirmation email queued in MailFake
            queued = mail_fake.queued_messages()
            assert len(queued) == 1
            assert "confirm" in (queued[0].text or "").lower()

            # Extract confirm URL from plain text
            confirm_line = next(
                line.strip()
                for line in (queued[0].text or "").splitlines()
                if "/newsletter/confirm/" in line
            )
            confirm_path = confirm_line.split("http://testserver", 1)[1]

            # GET confirm is scanner-safe (does not mutate status)
            get_confirm = await client.get(confirm_path)
            assert get_confirm.status_code == 200
            async with app.scope():
                assert await count_confirmed() == 0

            # POST confirm activates subscriber
            post_confirm = await client.post(confirm_path)
            assert post_confirm.status_code == 200
            async with app.scope():
                assert await count_confirmed() == 1
                async with db.session(read_only=True) as session:
                    sub = (
                        await session.scalars(
                            sa.select(Subscriber).where(Subscriber.email == "alice@example.com")
                        )
                    ).one()
                    assert sub.is_confirmed
                    weekly = (
                        await session.scalars(
                            sa.select(NewsletterList).where(NewsletterList.slug == "weekly")
                        )
                    ).one()
                assert weekly.id in await subscriber_list_ids(sub.id)

            # Re-subscribing an already-confirmed address sends no extra mail (anti-enumeration)
            before_count = len(mail_fake.queued_messages())
            again = await client.post("/newsletter/subscribe", data={"email": "alice@example.com"})
            assert again.status_code == 200
            await app.wait_background()
            assert len(mail_fake.queued_messages()) == before_count

            # RFC 8058 one-click unsubscribe POST
            async with app.scope():
                unsub_link = unsubscribe_url(sub.id, sub.email)
            unsub_path = unsub_link.split("http://testserver", 1)[1]
            unsub_get = await client.get(unsub_path)
            assert unsub_get.status_code == 200
            unsub_post = await client.post(unsub_path, data={"List-Unsubscribe": "One-Click"})
            assert unsub_post.status_code == 200
            async with app.scope():
                assert await count_confirmed() == 0


async def test_confirmation_rate_limit_caps_at_three_per_day() -> None:
    app = App(build_options())
    async with TestClient(app):
        await app.migrator().run()
        with MailFake(app.mail) as mail_fake:
            async with app.scope():
                for _ in range(CONFIRM_MAILS_PER_DAY + 2):
                    await subscribe("repeat@example.com")
            assert len(mail_fake.queued_messages()) == CONFIRM_MAILS_PER_DAY


async def test_lists_preference_center_and_targeted_issue_delivery() -> None:
    pkg = NewsletterPackage(
        can_edit=anyone,
        lists=sample_lists(),
        require_double_opt_in=False,
        subscribe_throttle=None,
    )
    app = App(build_options(pkg=pkg))
    async with TestClient(app) as client:
        await app.migrator().run()
        with MailFake(app.mail) as mail_fake:
            async with app.scope():
                alice = await subscribe("alice@example.com", "Alice", list_slugs=["weekly"])
                await subscribe("bob@example.com", "Bob", list_slugs=["releases"])
                prefs_link = preferences_url(alice.id, alice.email)
                async with db.session(read_only=True) as session:
                    releases = (
                        await session.scalars(
                            sa.select(NewsletterList).where(NewsletterList.slug == "releases")
                        )
                    ).one()
                    vip = (
                        await session.scalars(
                            sa.select(NewsletterList).where(NewsletterList.slug == "vip")
                        )
                    ).one()

            # Alice visits preference center: private "vip" list is NOT shown
            prefs_path = prefs_link.split("http://testserver", 1)[1]
            get_prefs = await client.get(prefs_path)
            assert get_prefs.status_code == 200
            assert "Release Notes" in get_prefs.text
            assert "VIP" not in get_prefs.text

            # Alice switches to Release Notes (and tries to sneak in private vip id — ignored!)
            post_prefs = await client.post(
                prefs_path,
                data={"name": "Alice Cooper", "list_ids": [str(releases.id), str(vip.id)]},
            )
            assert post_prefs.status_code == 200
            assert "Your preferences have been saved" in post_prefs.text

            async with app.scope():
                alice_lists = await subscriber_list_ids(alice.id)
                assert releases.id in alice_lists
                assert vip.id not in alice_lists

                # Send an issue targeted specifically to "releases" -> both Alice and Bob receive it
                issue = await create_issue(
                    subject="v2.0 Released",
                    body_markdown="Check out [the changelog](https://example.com/changelog).",
                    list_id=releases.id,
                )
                queued = await dispatch_issue(issue.id)
                assert queued == 2

            sent = mail_fake.sent_messages()
            assert len(sent) == 2
            recipients = {m.to[0].email for m in sent}
            assert recipients == {"alice@example.com", "bob@example.com"}
            for msg in sent:
                assert "List-Unsubscribe" in msg.headers
                assert msg.headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"

            async with app.scope(), db.session(read_only=True) as session:
                refreshed = await session.get(NewsletterIssue, issue.id)
                assert refreshed is not None
                assert refreshed.status == "sent"
                assert refreshed.sent_count == 2
                assert refreshed.failed_count == 0
                deliveries = list(
                    (
                        await session.scalars(
                            sa.select(NewsletterDelivery).where(
                                NewsletterDelivery.issue_id == issue.id
                            )
                        )
                    ).all()
                )
                assert len(deliveries) == 2
                assert all(d.status == "sent" for d in deliveries)


async def test_scheduled_issue_dispatch_and_test_send() -> None:
    pkg = NewsletterPackage(
        can_edit=anyone,
        require_double_opt_in=False,
        subscribe_throttle=None,
    )
    app = App(build_options(pkg=pkg))
    async with TestClient(app):
        await app.migrator().run()
        with MailFake(app.mail) as mail_fake:
            async with app.scope():
                await subscribe("reader@example.com", "Reader")
                issue = await create_issue(subject="Scheduled Digest", body_markdown="Hello!")

                # Test send does not change issue status
                await send_test_issue(issue, "tester@example.com")
                sent = mail_fake.sent_messages()
                assert len(sent) == 1
                assert sent[0].subject == "[Test] Scheduled Digest"

                # Schedule in the future -> run_scheduled_issues does not send yet
                future = dates.now() + timedelta(hours=2)
                scheduled = await schedule_issue(issue.id, future)
                assert scheduled.status == "scheduled"
                report_early = await run_scheduled_issues()
                assert report_early.dispatched == 0

                # Unschedule reverts to draft
                reverted = await unschedule_issue(issue.id)
                assert reverted.status == "draft"

                # Schedule in the past -> run_scheduled_issues dispatches it
                past = dates.now() - timedelta(minutes=1)
                await schedule_issue(issue.id, past)
                report_due = await run_scheduled_issues()
                assert report_due.dispatched == 1
                assert report_due.issue_ids == (issue.id,)
                assert len(mail_fake.sent_messages()) == 2

                # Running again is idempotent
                report_again = await run_scheduled_issues()
                assert report_again.dispatched == 0


async def test_confirm_subscriber_rejects_bad_token() -> None:
    app = App(build_options())
    async with TestClient(app):
        await app.migrator().run()
        with MailFake(app.mail):
            async with app.scope():
                sub = await subscribe("badtoken@example.com")
                assert await confirm_subscriber(sub.id, "wrong-token") is None
