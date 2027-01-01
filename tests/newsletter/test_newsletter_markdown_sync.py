"""Tests for Markdown (.md) syncing, Studio .md import, and Visual Page Builder creation."""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa
from karu import App, db
from karu.testing import TestClient
from newsletter_app import (
    build_options,
    csrf_from,
    login_studio,
    sample_lists,
    seed_editor,
)

from karu_contrib.newsletter import (
    NewsletterIssue,
    NewsletterPackage,
    anyone,
    parse_issue_markdown,
    sync_markdown_dir,
)
from karu_contrib.pages import PagesPackage


def test_parse_yaml_and_toml_frontmatter() -> None:
    yaml_md = """---
subject: "Weekly Dispatch #42"
preview_text: Highlights from this week
list: weekly
is_public: false
scheduled_at: 2027-02-01T09:00:00Z
---

# Welcome

Hello **world**!
"""
    parsed = parse_issue_markdown(yaml_md, fallback_name="dispatch-42")
    assert parsed.subject == "Weekly Dispatch #42"
    assert parsed.slug == "dispatch-42"
    assert parsed.preview_text == "Highlights from this week"
    assert parsed.list_slug == "weekly"
    assert parsed.is_public is False
    assert parsed.scheduled_at is not None
    assert "Hello **world**!" in parsed.body_markdown

    toml_md = """+++
title = "Release 2.0"
slug = "release-2-0"
summary = "Big update"
list = "releases"
+++

Shipped today.
"""
    parsed_toml = parse_issue_markdown(toml_md, fallback_name="ignored")
    assert parsed_toml.subject == "Release 2.0"
    assert parsed_toml.slug == "release-2-0"
    assert parsed_toml.preview_text == "Big update"
    assert parsed_toml.list_slug == "releases"
    assert parsed_toml.is_public is True

    h1_only = "# Heading Fallback\n\nBody text."
    parsed_h1 = parse_issue_markdown(h1_only, fallback_name="note")
    assert parsed_h1.subject == "Heading Fallback"


@pytest.mark.asyncio
async def test_sync_markdown_dir_create_update_skip_and_prune(tmp_path: Path) -> None:
    md_dir = tmp_path / "newsletters"
    md_dir.mkdir()
    issue_a = md_dir / "issue-a.md"
    issue_a.write_text(
        "---\nsubject: First Draft\nlist: weekly\n---\n\nInitial body.\n",
        encoding="utf-8",
    )
    issue_b = md_dir / "issue-b.md"
    issue_b.write_text(
        "---\nsubject: Second Draft\n---\n\nSecond body.\n",
        encoding="utf-8",
    )

    outside = tmp_path / "secret.md"
    outside.write_text("# Secret\n", encoding="utf-8")
    (md_dir / "escape.md").symlink_to(outside)

    pkg = NewsletterPackage(can_edit=anyone, lists=sample_lists(), newsletters_dir=md_dir)
    app = App(build_options(pkg))
    async with app:
        await app.migrator().run()
        async with app.scope():
            report1 = await sync_markdown_dir(md_dir)
            assert report1.created == 2
            assert report1.updated == 0
            assert report1.skipped == 0
            assert len(report1.errors) == 1
            assert "symlink" in report1.errors[0].lower()

            # Re-running with no changes skips both
            report2 = await sync_markdown_dir(md_dir)
            assert report2.created == 0
            assert report2.updated == 0
            assert report2.skipped == 2

            # Modify issue-a.md and mark issue-b as sent
            issue_a.write_text(
                "---\nsubject: Updated Draft\nlist: weekly\n---\n\nUpdated body.\n",
                encoding="utf-8",
            )
            async with db.session() as session:
                b_row = (
                    await session.scalars(
                        sa.select(NewsletterIssue).where(
                            NewsletterIssue.source_ref == "md:issue-b.md"
                        )
                    )
                ).one()
                b_row.status = "sent"
                await session.flush()
            issue_b.write_text(
                "---\nsubject: Mutated Sent\n---\n\nShould not overwrite.\n", encoding="utf-8"
            )

            report3 = await sync_markdown_dir(md_dir)
            assert report3.updated == 1
            assert report3.skipped == 1

            async with db.session(read_only=True) as session:
                a_row = (
                    await session.scalars(
                        sa.select(NewsletterIssue).where(
                            NewsletterIssue.source_ref == "md:issue-a.md"
                        )
                    )
                ).one()
                b_row = (
                    await session.scalars(
                        sa.select(NewsletterIssue).where(
                            NewsletterIssue.source_ref == "md:issue-b.md"
                        )
                    )
                ).one()
                assert a_row.subject == "Updated Draft"
                assert b_row.subject == "Second Draft"

            # Delete issue-a.md and prune
            issue_a.unlink()
            report4 = await sync_markdown_dir(md_dir, prune=True)
            assert report4.pruned == 1


@pytest.mark.asyncio
async def test_studio_import_md_and_new_issue_visual_page_builder() -> None:
    pkg = NewsletterPackage(can_edit=anyone, lists=sample_lists())
    app = App(build_options(pkg, extra_packages=(PagesPackage(can_edit=anyone),)))
    async with app:
        await app.migrator().run()
        await seed_editor(app, email="editor@example.com")

        async with TestClient(app) as client:
            await login_studio(client, email="editor@example.com")

            # 1. Studio .md import via pasted Markdown
            index_res = await client.get("/newsletter-studio/issues")
            assert index_res.status_code == 200
            assert "Import Markdown (.md) file" in index_res.text
            token = csrf_from(index_res.text)

            md_payload = (
                "---\nsubject: Imported Dispatch\npreview_text: From Studio\n---\n\n"
                "Hello **Markdown**!"
            )
            import_res = await client.post(
                "/newsletter-studio/issues/import-md",
                data={"_token": token, "md_text": md_payload},
                files={"md_file": ("", b"", "application/octet-stream")},
                follow_redirects=False,
            )
            assert import_res.status_code == 303
            assert "/newsletter-studio/issues/" in import_res.headers["location"]
            assert import_res.headers["location"].endswith("/edit")

            edit_res = await client.get(import_res.headers["location"])
            assert edit_res.status_code == 200
            assert "Imported Dispatch" in edit_res.text
            assert "Open Visual Page Builder" in edit_res.text

            # 2. New issue -> direct launch into Visual Page Builder
            new_res = await client.get("/newsletter-studio/issues/new")
            assert new_res.status_code == 200
            assert "Open Visual Page Builder" in new_res.text
            token2 = csrf_from(new_res.text)

            visual_res = await client.post(
                "/newsletter-studio/issues",
                data={
                    "_token": token2,
                    "subject": "Visual Launch Issue",
                    "preview_text": "Built with blocks",
                    "action": "visual",
                },
                follow_redirects=False,
            )
            assert visual_res.status_code == 303
            assert visual_res.headers["location"].endswith("/blocks")

            builder_res = await client.get(visual_res.headers["location"])
            assert builder_res.status_code == 200
            assert "Back to issue" in builder_res.text
            assert "Preview &amp; Send" in builder_res.text
            assert 'id="kp-publish-btn"' not in builder_res.text
            assert 'id="kp-preview-link"' not in builder_res.text
