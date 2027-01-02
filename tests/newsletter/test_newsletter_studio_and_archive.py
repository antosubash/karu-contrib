"""Studio CRUD, CSV import/export, CLI commands, and public archive tests for newsletter."""

from __future__ import annotations

from karu import App
from karu.testing import TestClient
from newsletter_app import build_options, csrf_from, login_studio, sample_lists, seed_editor

from karu_contrib.newsletter import (
    NewsletterPackage,
    anyone,
    create_issue,
    dispatch_issue,
    import_subscribers_csv,
    subscribe,
)


async def test_studio_workflows_lists_subscribers_csv_and_issues() -> None:
    pkg = NewsletterPackage(
        can_edit=anyone,
        lists=sample_lists(),
        require_double_opt_in=False,
        subscribe_throttle=None,
    )
    app = App(build_options(pkg=pkg))
    async with TestClient(app) as client:
        await app.migrator().run()
        await seed_editor(app)
        await login_studio(client)

        # Overview
        overview = await client.get("/newsletter-studio/")
        assert overview.status_code == 200
        assert "Confirmed subscribers" in overview.text

        # Lists index & create
        lists_page = await client.get("/newsletter-studio/lists")
        assert lists_page.status_code == 200
        assert "Weekly Digest" in lists_page.text

        new_list_page = await client.get("/newsletter-studio/lists/new")
        token = csrf_from(new_list_page.text)
        create_list = await client.post(
            "/newsletter-studio/lists",
            data={
                "_token": token,
                "name": "Changelog",
                "slug": "changelog",
                "description": "Monthly changelog",
                "is_public": "1",
            },
        )
        assert create_list.status_code == 303

        # CSV import via Studio POST
        subs_page = await client.get("/newsletter-studio/subscribers")
        token = csrf_from(subs_page.text)
        csv_text = (
            "email,name,lists\n"
            "alice@example.com,Alice,weekly\n"
            "=evil@example.com,Bad,\n"
            "bob@example.com,=SUM(1+1),changelog\n"
        )
        imp_resp = await client.post(
            "/newsletter-studio/subscribers/import",
            data={"_token": token, "csv_text": csv_text, "default_status": "confirmed"},
        )
        assert imp_resp.status_code == 303

        # CSV export with formula-injection protection
        csv_resp = await client.get("/newsletter-studio/subscribers?format=csv")
        assert csv_resp.status_code == 200
        assert "text/csv" in csv_resp.headers["content-type"]
        assert "alice@example.com" in csv_resp.text
        assert "'=SUM(1+1)" in csv_resp.text

        # Create, preview, confirm-send, and send issue via Studio
        new_issue = await client.get("/newsletter-studio/issues/new")
        token = csrf_from(new_issue.text)
        created = await client.post(
            "/newsletter-studio/issues",
            data={
                "_token": token,
                "subject": "Studio Launch",
                "preview_text": "First issue from Studio",
                "body_markdown": "Welcome to **Karu Newsletter**!",
                "is_public": "1",
            },
        )
        assert created.status_code == 303
        issue_id = int(created.headers["location"].rstrip("/").split("/")[-2])

        confirm_page = await client.get(f"/newsletter-studio/issues/{issue_id}/send")
        assert confirm_page.status_code == 200
        token = csrf_from(confirm_page.text)
        sent_resp = await client.post(
            f"/newsletter-studio/issues/{issue_id}/send",
            data={"_token": token},
        )
        assert sent_resp.status_code == 303

        # Public archive shows the sent issue
        archive = await client.get("/newsletter/")
        assert archive.status_code == 200
        assert "Studio Launch" in archive.text

        detail = await client.get("/newsletter/issues/studio-launch")
        assert detail.status_code == 200
        assert "<strong>Karu Newsletter</strong>" in detail.text


async def test_private_issues_hidden_from_public_archive() -> None:
    pkg = NewsletterPackage(
        can_edit=anyone,
        require_double_opt_in=False,
        subscribe_throttle=None,
    )
    app = App(build_options(pkg=pkg))
    async with TestClient(app) as client:
        await app.migrator().run()
        async with app.scope():
            await subscribe("one@example.com")
            priv = await create_issue(
                subject="Internal Memo",
                body_markdown="Secret",
                is_public=False,
            )
            await dispatch_issue(priv.id)

        archive = await client.get("/newsletter/")
        assert archive.status_code == 200
        assert "Internal Memo" not in archive.text

        detail = await client.get(f"/newsletter/issues/{priv.slug}")
        assert detail.status_code == 404


async def test_csv_import_handles_errors_cleanly() -> None:
    app = App(build_options())
    async with TestClient(app):
        await app.migrator().run()
        async with app.scope():
            report = await import_subscribers_csv(
                "email,name\ngood@example.com,Good\nnot-an-email,Bad\n"
            )
            assert report.imported == 1
            assert report.skipped == 1
            assert len(report.errors) == 1
