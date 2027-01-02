"""Tests for deliverability, suppression, personalization, welcome emails, segments, templates,
bulk actions, image uploads, RSS/Atom feeds, and embed snippets."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from karu import App, db
from karu.testing import MailFake, TestClient
from newsletter_app import (
    build_options,
    csrf_from,
    login_studio,
    sample_lists,
    seed_editor,
)

from karu_contrib.newsletter import (
    ListConfig,
    NewsletterDelivery,
    NewsletterIssue,
    NewsletterPackage,
    Subscriber,
    anyone,
    create_issue,
    dispatch_issue,
    duplicate_issue,
    inline_email_styles,
    pause_issue,
    record_bounce,
    record_complaint,
    render_merge_tags,
    resume_issue,
    retry_failed_deliveries,
    subscribe,
)


def test_merge_tags_and_inline_email_styles() -> None:
    rendered = render_merge_tags(
        'Hi {{ first_name | default("friend") }} ({{ email }})!',
        name="Ada Lovelace",
        email="ada@example.com",
    )
    assert rendered == "Hi Ada (ada@example.com)!"

    fallback = render_merge_tags(
        'Hello {{ name | default("there") }}',
        name="",
        email="anon@example.com",
    )
    assert fallback == "Hello there"

    escaped = render_merge_tags(
        "Hi {{ name }}",
        name="<script>alert(1)</script>",
        escape_html=True,
    )
    assert "<script>" not in escaped
    assert "&lt;script&gt;" in escaped

    raw_html = (
        '<section class="kp-hero"><svg><path d="M0 0"/></svg>'
        '<h1 class="kp-hero-title">Hello</h1>'
        '<a class="kp-btn kp-btn-primary" href="https://example.com">Go</a></section>'
    )
    inlined = inline_email_styles(raw_html)
    assert "<svg>" not in inlined
    assert 'style="background:#0b6072;' in inlined
    assert "display:inline-block;" in inlined


@pytest.mark.asyncio
async def test_welcome_email_legal_footer_reply_to_and_personalization() -> None:
    pkg = NewsletterPackage(
        can_edit=anyone,
        lists=(
            ListConfig(
                slug="weekly",
                name="Weekly",
                is_default=True,
                is_public=True,
                from_name="Weekly Team",
                from_email="weekly@example.com",
                reply_to="replies@example.com",
                welcome_subject='Welcome {{ first_name | default("friend") }}!',
                welcome_markdown="Glad you joined, **{{ name }}**.",
            ),
        ),
        require_double_opt_in=False,
        subscribe_throttle=None,
        postal_address="Karu Inc., 1010 Vienna, Austria",
        footer_text="You are receiving this because you subscribed.",
    )
    app = App(build_options(pkg))
    async with app:
        await app.migrator().run()
        with MailFake(app.mail) as mail_fake:
            async with app.scope():
                sub = await subscribe("ada@example.com", "Ada Lovelace", list_slugs=["weekly"])
                assert sub.is_confirmed

                # Welcome email was queued with merge tags, per-list sender, and legal footer
                queued = mail_fake.queued_messages()
                assert len(queued) == 1
                welcome = queued[0]
                assert welcome.subject == "Welcome Ada!"
                assert "Karu Inc., 1010 Vienna, Austria" in (welcome.text or "")
                assert "replies@example.com" in str(welcome.reply_to)

                # Personalized issue send
                issue = await create_issue(
                    subject='Hello {{ first_name | default("there") }}',
                    body_markdown="Personal note for **{{ name }}**.",
                    list_id=None,
                )
                await dispatch_issue(issue.id)
                sent = mail_fake.sent_messages()
                assert len(sent) == 1
                assert sent[0].subject == "Hello Ada"
                assert "Personal note for Ada Lovelace." in (sent[0].text or "")
                assert "Karu Inc., 1010 Vienna, Austria" in (sent[0].text or "")


@pytest.mark.asyncio
async def test_suppression_bounce_webhook_and_segments() -> None:
    pkg = NewsletterPackage(
        can_edit=anyone,
        lists=sample_lists(),
        require_double_opt_in=False,
        subscribe_throttle=None,
        bounce_webhook_secret="super-secret-token",
    )
    app = App(build_options(pkg))
    async with app:
        await app.migrator().run()
        with MailFake(app.mail) as mail_fake:
            async with app.scope():
                await subscribe("vip@example.com", "VIP Reader", tags=["vip"])
                await subscribe("regular@example.com", "Regular Reader", tags=["general"])
                await subscribe("bounced@example.com", "Dead Box")
                await subscribe("spam@example.com", "Complainer")

                # Suppress via helper & complaint
                b = await record_bounce("bounced@example.com", reason="550 User unknown")
                assert b is not None and b.status == "bounced" and b.is_suppressed
                c = await record_complaint("spam@example.com", reason="Marked spam")
                assert c is not None and c.status == "complained" and c.is_suppressed

                # Suppressed email cannot re-subscribe silently
                resub = await subscribe("bounced@example.com", "Dead Box")
                assert resub.status == "bounced"

                # Tag segment targets only tag:vip
                vip_issue = await create_issue(
                    subject="VIP Only",
                    body_markdown="Secret update.",
                    segment_filter="tag:vip",
                )
                count = await dispatch_issue(vip_issue.id)
                assert count == 1
                assert len(mail_fake.sent_messages()) == 1

        # Bounce webhook authentication & batch suppression
        async with TestClient(app) as client:
            bad = await client.post(
                "/newsletter/webhooks/bounce",
                json={"email": "regular@example.com", "type": "bounce"},
                headers={"Authorization": "Bearer wrong"},
            )
            assert bad.status_code == 403

            ok = await client.post(
                "/newsletter/webhooks/bounce",
                json={
                    "events": [
                        {
                            "email": "regular@example.com",
                            "type": "complaint",
                            "reason": "Feedback loop",
                        }
                    ]
                },
                headers={"Authorization": "Bearer super-secret-token"},
            )
            assert ok.status_code == 200
            assert ok.json()["suppressed"] == 1

            async with app.scope(), db.session(read_only=True) as session:
                reg = (
                    await session.scalars(
                        sa.select(Subscriber).where(Subscriber.email == "regular@example.com")
                    )
                ).one()
                assert reg.status == "complained"


@pytest.mark.asyncio
async def test_templates_duplicate_pause_retry_bulk_upload_and_feeds() -> None:
    pkg = NewsletterPackage(
        can_edit=anyone,
        lists=sample_lists(),
        require_double_opt_in=False,
        subscribe_throttle=None,
    )
    app = App(build_options(pkg))
    async with app:
        await app.migrator().run()
        await seed_editor(app)
        async with app.scope():
            sub1 = await subscribe("one@example.com", "One", source="blog")
            sub2 = await subscribe("two@example.com", "Two")

            # Create issue & duplicate as template
            base = await create_issue(subject="Weekly Layout", body_markdown="Hello **world**.")
            tpl = await duplicate_issue(base.id, as_template=True)
            assert tpl.is_template is True

            # Templates cannot be dispatched directly
            with pytest.raises(ValueError, match="reusable template"):
                await dispatch_issue(tpl.id)

            # Dispatch base issue so RSS/Atom have a sent public issue
            await dispatch_issue(base.id)

            # Simulate a failed delivery + retry_failed_deliveries
            async with db.session() as session:
                d = (
                    await session.scalars(
                        sa.select(NewsletterDelivery).where(
                            NewsletterDelivery.issue_id == base.id,
                            NewsletterDelivery.subscriber_id == sub1.id,
                        )
                    )
                ).one()
                d.status = "failed"
                d.error = "Temporary hiccup"
                await session.flush()

            retried = await retry_failed_deliveries(base.id)
            assert retried == 1

            # Pause / resume state machine
            async with db.session() as session:
                row = await session.get(NewsletterIssue, base.id)
                assert row is not None
                row.status = "sending"
                await session.flush()
            paused = await pause_issue(base.id)
            assert paused.status == "paused"
            resumed = await resume_issue(base.id)
            assert resumed.status == "sending"

        async with TestClient(app) as client:
            # RSS & Atom feeds
            rss = await client.get("/newsletter/feed.xml")
            assert rss.status_code == 200
            assert "application/rss+xml" in rss.headers["content-type"]
            assert "Weekly Layout" in rss.text

            atom = await client.get("/newsletter/atom.xml")
            assert atom.status_code == 200
            assert "application/atom+xml" in atom.headers["content-type"]
            assert "Weekly Layout" in atom.text

            # Studio login -> bulk tag, subscriber activity, embed snippet, image upload
            await login_studio(client)

            lists_page = await client.get("/newsletter-studio/lists")
            assert lists_page.status_code == 200
            assert "Embed signup form on any website" in lists_page.text

            subs_page = await client.get("/newsletter-studio/subscribers")
            assert subs_page.status_code == 200
            token = csrf_from(subs_page.text)
            bulk_res = await client.post(
                "/newsletter-studio/subscribers/bulk",
                data={
                    "_token": token,
                    "subscriber_ids": [str(sub1.id), str(sub2.id)],
                    "bulk_action": "add_tag",
                    "bulk_tag": "launch",
                },
                follow_redirects=False,
            )
            assert bulk_res.status_code == 303

            edit_sub = await client.get(f"/newsletter-studio/subscribers/{sub1.id}/edit")
            assert edit_sub.status_code == 200
            assert "launch" in edit_sub.text
            assert "Weekly Layout" in edit_sub.text

            # Image upload for written editor toolbar
            new_issue = await client.get(f"/newsletter-studio/issues/new?template={tpl.id}")
            assert new_issue.status_code == 200
            assert "Weekly Layout" in new_issue.text
            token2 = csrf_from(new_issue.text)

            png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
            upload_res = await client.post(
                "/newsletter-studio/media/upload",
                data={"_token": token2},
                files={"image": ("banner.png", png_bytes, "image/png")},
            )
            assert upload_res.status_code == 200
            payload = upload_res.json()
            assert payload["alt"] == "banner"
            assert payload["url"]
