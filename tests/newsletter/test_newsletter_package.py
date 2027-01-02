"""Package contract, validation, and cross-module integration tests for karu_contrib.newsletter."""

from __future__ import annotations

from pathlib import Path

import pytest
from karu import App, Options, StartupError, db
from karu.auth import ModelUsers
from karu.config import read_testing_env
from karu.testing import TestClient
from karu.testing.contracts import contract_package
from karu.testing.i18n import assert_translations_complete
from newsletter_app import (
    USER_MIGRATION,
    User,
    build_options,
    csrf_from,
    login_studio,
    seed_editor,
)

import karu_contrib.newsletter as newsletter_pkg
from karu_contrib.admin import AdminPackage
from karu_contrib.content import ContentEntry, ContentPackage
from karu_contrib.newsletter import ListConfig, NewsletterIssue, NewsletterPackage, anyone
from karu_contrib.newsletter.admin import newsletter_admin_pages
from karu_contrib.pages import PagesPackage


def test_every_text_is_translated() -> None:
    source = Path(newsletter_pkg.__file__).parent
    options = Options(
        env=read_testing_env(),
        base_path=source,
        locales_path=str(source / "locales"),
        views_path=str(source / "views"),
    )
    assert_translations_complete(App(options), "es")


async def test_newsletter_package_passes_contract() -> None:
    await contract_package(NewsletterPackage())


def test_newsletter_package_validates_bad_options() -> None:
    bad_cases = [
        NewsletterPackage(editor_path="/"),
        NewsletterPackage(public_path="/"),
        NewsletterPackage(editor_path="/nl", public_path="/nl"),
        NewsletterPackage(archive_per_page=0),
        NewsletterPackage(default_locale="bad locale!"),
        NewsletterPackage(from_email="not-an-email"),
        NewsletterPackage(lists=(ListConfig(slug="BAD SLUG", name="Bad"),)),
        NewsletterPackage(
            lists=(
                ListConfig(slug="dup", name="One"),
                ListConfig(slug="dup", name="Two"),
            )
        ),
    ]
    for pkg in bad_cases:
        with pytest.raises(StartupError):
            App(
                Options(
                    env=read_testing_env({"DB_CONNECTION": "sqlite", "DB_DATABASE": ":memory:"}),
                    packages=(pkg,),
                    users=ModelUsers(User),
                    migrations=(USER_MIGRATION,),
                )
            )


async def test_admin_integration_renders_summary() -> None:
    admin_pkg = AdminPackage(
        can_enter=anyone,
        pages=newsletter_admin_pages(can_view=anyone),
    )
    app = App(build_options(extra_packages=(admin_pkg,)))
    async with TestClient(app) as client:
        await app.migrator().run()
        await seed_editor(app)
        login_page = await client.get("/admin/login")
        token = csrf_from(login_page.text)
        await client.post(
            "/admin/login",
            data={"_token": token, "email": "editor@example.com", "password": "secret123456"},
        )
        resp = await client.get("/admin/newsletter")
        assert resp.status_code == 200
        assert "Open Newsletter Studio" in resp.text


async def test_pages_integration_registers_signup_block_and_visual_issue() -> None:
    pages_pkg = PagesPackage(can_edit=anyone)
    app = App(build_options(extra_packages=(pages_pkg,)))
    async with TestClient(app) as client:
        await app.migrator().run()
        await seed_editor(app)
        await login_studio(client)

        # Create an issue and edit its visual blocks via PagesPackage
        create_page = await client.get("/newsletter-studio/issues/new")
        token = csrf_from(create_page.text)
        resp = await client.post(
            "/newsletter-studio/issues",
            data={"_token": token, "subject": "Visual Issue", "body_markdown": "Fallback"},
        )
        assert resp.status_code == 303
        edit_url = resp.headers["location"]
        issue_id = int(edit_url.rstrip("/").split("/")[-2])

        blocks_page = await client.get(f"/newsletter-studio/issues/{issue_id}/blocks")
        assert blocks_page.status_code == 200

        save_resp = await client.put(
            f"/newsletter-studio/issues/{issue_id}/blocks",
            json={
                "blocks": [
                    {
                        "id": "b1",
                        "type": "hero",
                        "props": {"heading": "Hello Visual World"},
                    }
                ]
            },
            headers={"x-csrf-token": token},
        )
        assert save_resp.status_code == 200
        assert save_resp.json()["ok"] is True

        preview = await client.get(f"/newsletter-studio/issues/{issue_id}")
        assert preview.status_code == 200
        assert "Hello Visual World" in preview.text


async def test_content_optional_send_as_newsletter_integration() -> None:
    content_pkg = ContentPackage(can_edit=anyone)
    app = App(build_options(extra_packages=(content_pkg,)))
    async with TestClient(app) as client:
        await app.migrator().run()
        await seed_editor(app)
        await login_studio(client, prefix="/content-studio")

        async with app.scope(), db.session() as session:
            entry = ContentEntry(
                collection_slug="articles",
                title="Launch Announcement",
                slug="launch-announcement",
                summary="We just shipped!",
                body_markdown="Full details here.",
                status="published",
            )
            session.add(entry)
            await session.flush()
            entry_id = entry.id

        # Public content page shows signup form pointing to /newsletter/subscribe
        pub = await client.get("/articles/launch-announcement")
        assert pub.status_code == 200
        assert "/newsletter/subscribe" in pub.text

        # Content Studio "Send as Newsletter" creates a draft NewsletterIssue and redirects
        edit_page = await client.get(f"/content-studio/entries/{entry_id}/edit")
        assert "Send as Newsletter" in edit_page.text
        token = csrf_from(edit_page.text)
        send_resp = await client.post(
            f"/content-studio/entries/{entry_id}/issue",
            data={"_token": token},
        )
        assert send_resp.status_code == 303
        assert send_resp.headers["location"].startswith("/newsletter-studio/issues/")

        async with app.scope(), db.session(read_only=True) as session:
            import sqlalchemy as sa

            issues = list((await session.scalars(sa.select(NewsletterIssue))).all())
            assert len(issues) == 1
            assert issues[0].subject == "Launch Announcement"
            assert issues[0].source_ref == f"content:entry:{entry_id}"
            assert "Full details here." in issues[0].body_markdown
