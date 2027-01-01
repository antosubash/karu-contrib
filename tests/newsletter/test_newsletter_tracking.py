"""Open and click tracking security and metrics tests for karu_contrib.newsletter."""

from __future__ import annotations

import re

import sqlalchemy as sa
from karu import App, db
from karu.testing import MailFake, TestClient
from newsletter_app import build_options

from karu_contrib.newsletter import (
    NewsletterClicked,
    NewsletterDelivery,
    NewsletterOpened,
    NewsletterPackage,
    anyone,
    create_issue,
    dispatch_issue,
    issue_metrics,
    subscribe,
)
from karu_contrib.newsletter.tracking import PIXEL_GIF, verify_click_token, verify_open_token


async def test_open_pixel_and_click_redirect_record_metrics_and_block_forgeries() -> None:
    pkg = NewsletterPackage(
        can_edit=anyone,
        require_double_opt_in=False,
        track_opens=True,
        track_clicks=True,
        subscribe_throttle=None,
    )
    app = App(build_options(pkg=pkg))
    opened_events: list[NewsletterOpened] = []
    clicked_events: list[NewsletterClicked] = []
    app.events.listen(NewsletterOpened, opened_events.append)
    app.events.listen(NewsletterClicked, clicked_events.append)

    async with TestClient(app) as client:
        await app.migrator().run()
        with MailFake(app.mail) as mail_fake:
            async with app.scope():
                await subscribe("metrics@example.com", "Metrics Reader")
                issue = await create_issue(
                    subject="Tracked Issue",
                    body_markdown="Read [Karu Docs](https://karu.dev/docs) now!",
                )
                await dispatch_issue(issue.id)

            sent = mail_fake.sent_messages()
            assert len(sent) == 1
            html_body = sent[0].html or ""

        # Extract open pixel URL and click redirect URL
        open_match = re.search(r"http://testserver(/newsletter/t/o/[^\"'\s>]+)", html_body)
        click_match = re.search(r"http://testserver(/newsletter/t/c/[^\"'\s>]+)", html_body)
        assert open_match is not None
        assert click_match is not None

        # Hit open pixel twice -> unique_open_count=1, open_count=2
        r1 = await client.get(open_match.group(1))
        assert r1.status_code == 200
        assert r1.content == PIXEL_GIF
        assert r1.headers["content-type"] == "image/gif"
        r2 = await client.get(open_match.group(1))
        assert r2.status_code == 200

        # Hit click link twice -> 302 to https://karu.dev/docs, unique_click_count=1, click_count=2
        c1 = await client.get(click_match.group(1))
        assert c1.status_code == 302
        assert c1.headers["location"] == "https://karu.dev/docs"
        c2 = await client.get(click_match.group(1))
        assert c2.status_code == 302

        assert len(opened_events) == 2
        assert opened_events[0].first_open is True
        assert opened_events[1].first_open is False
        assert len(clicked_events) == 2
        assert clicked_events[0].first_click is True
        assert clicked_events[1].first_click is False

        async with app.scope():
            metrics = await issue_metrics(issue.id)
            assert metrics.sent_count == 1
            assert metrics.unique_open_count == 1
            assert metrics.open_count == 2
            assert metrics.open_rate == 100.0
            assert metrics.unique_click_count == 1
            assert metrics.click_count == 2
            assert metrics.click_rate == 100.0
            assert metrics.top_links == (("https://karu.dev/docs", 2),)

        # Forged click token returns 403 (no open redirect!)
        forged_click = await client.get("/newsletter/t/c/forged.signature")
        assert forged_click.status_code == 403

        # Forged open token still returns pixel cleanly without mutating DB
        forged_open = await client.get("/newsletter/t/o/9999.bad")
        assert forged_open.status_code == 200
        assert forged_open.content == PIXEL_GIF

        async with app.scope():
            assert verify_open_token("9999.bad") is None
            assert verify_click_token("forged.signature") is None
            async with db.session(read_only=True) as session:
                deliveries = list((await session.scalars(sa.select(NewsletterDelivery))).all())
                assert deliveries[0].open_count == 2
                assert deliveries[0].click_count == 2
