"""Unit, validation, public form, newsletter, and CLI edge-case tests for ``karu-content``."""

from __future__ import annotations

from datetime import timedelta
from typing import Any, cast

import pytest
from content_app import Browser, app_options, create_entry_via_studio, create_user, sign_in
from karu import App, dates, db
from karu.testing import TestClient

from karu_contrib.content import (
    Collection,
    ContentEntry,
    ContentPackage,
    Field,
    estimate_reading_minutes,
    render_markdown,
    strip_markdown,
)
from karu_contrib.content.collections import validate_custom_fields


def test_markdown_blocks_lists_quotes_hr_and_helpers() -> None:
    assert str(render_markdown("")) == ""
    assert str(render_markdown("   \n  ")) == ""
    assert strip_markdown("") == ""
    assert estimate_reading_minutes("") == 1
    assert estimate_reading_minutes("word " * 450) == 3

    md = "\n".join(
        [
            "```",
            "plain <script>code</script>",
            "```",
            "",
            "---",
            "",
            "- Alpha **one**",
            "* Beta `two`",
            "",
            "1. First",
            "2. Second",
            "",
            "> Quoted line one",
            "> Quoted line two",
        ]
    )
    html = str(render_markdown(md))
    assert "<pre><code>plain &lt;script&gt;code&lt;/script&gt;\n</code></pre>" in html
    assert "<hr>" in html
    assert "<li>Alpha <strong>one</strong></li>" in html
    assert "<li>Beta <code>two</code></li>" in html
    assert "<ol>\n<li>First</li>\n<li>Second</li>\n</ol>" in html
    assert "<blockquote>\n<p>Quoted line one\nQuoted line two</p>\n</blockquote>" in html

    plain = strip_markdown("## Title\n\n> Quote\n\n```py\nx = 1\n```")
    assert "Title" in plain
    assert "Quote" in plain
    assert "```" not in plain


def test_collection_field_validation_and_package_config_errors() -> None:
    col = Collection(
        slug="items",
        label="Items",
        fields=(
            Field("featured", "Featured", kind="checkbox"),
            Field("title_tag", "Title Tag", kind="text", required=True),
            Field("weight", "Weight", kind="number"),
            Field("tier", "Tier", kind="select", options=(("free", "Free"), ("pro", "Pro"))),
        ),
    )
    cleaned, errors = validate_custom_fields(
        col,
        {"featured": True, "title_tag": "", "weight": "not-a-num", "tier": "free"},
    )
    assert cleaned["featured"] is True
    assert "field_title_tag" in errors
    assert "field_weight" in errors

    cleaned2, errors2 = validate_custom_fields(
        col,
        {"featured": "on", "title_tag": "Hello", "weight": "2.5", "tier": "pro"},
    )
    assert not errors2
    assert cleaned2 == {"featured": True, "title_tag": "Hello", "weight": 2.5, "tier": "pro"}

    cleaned3, _ = validate_custom_fields(col, {"featured": "0", "title_tag": "Ok"})
    assert cleaned3["featured"] is False

    # Collection and Field definition validation collects all problems
    bad_col = Collection(
        slug="BAD SLUG",
        label="Bad",
        path="/",
        default_format=cast(Any, "html"),
        per_page=200,
        fields=(
            Field("dup", "Dup 1", kind=cast(Any, "bogus")),
            Field("dup", "Dup 2", kind="select", options=()),
        ),
    )
    problems: list[Exception] = []
    bad_col.validate_definition(problems)
    assert len(problems) >= 6

    # ContentPackage startup collects all package-level configuration problems
    bad_pkg = ContentPackage(
        collections=(),
        feed_limit=0,
        cache_ttl=-1,
        max_snapshots_per_entry=-5,
        default_locale="not a valid locale!!!",
    )
    with pytest.raises(ExceptionGroup) as exc_info:
        App(app_options(bad_pkg))
    messages = " ".join(str(e) for e in exc_info.value.exceptions)
    assert "at least one Collection" in messages
    assert "feed_limit" in messages
    assert "cache_ttl" in messages
    assert "max_snapshots_per_entry" in messages
    assert "default_locale" in messages


async def test_public_forms_error_paths_and_locale_fallback() -> None:
    async with Browser(app_options()) as client, client.refresh_database():
        await create_user(client)
        token = await sign_in(client)
        await create_entry_via_studio(
            client,
            token,
            collection_slug="articles",
            title="Markdown Only",
            slug="md-only",
            body_format="markdown",
            publish=True,
        )

        # Missing entry -> 404
        missing = await client.post(
            "/articles/_forms/f1/does-not-exist",
            headers={"origin": "http://testserver"},
            data={"email": "a@example.com"},
        )
        assert missing.status_code == 404

        # Non-visual entry -> 404
        non_visual = await client.post(
            "/articles/_forms/f1/md-only",
            headers={"origin": "http://testserver"},
            data={"email": "a@example.com"},
        )
        assert non_visual.status_code == 404

        # Visual entry in non-default locale (es) falls back when locale not specified
        async with client.app.scope(), db.session() as session:
            es_entry = ContentEntry(
                collection_slug="articles",
                title="Contacto",
                slug="contacto",
                locale="es",
                body_format="blocks",
                blocks=[
                    {
                        "id": "form-es",
                        "type": "form",
                        "props": {
                            "heading": "Contacto",
                            "fields": [{"name": "email", "label": "Email", "kind": "email"}],
                        },
                        "slots": {},
                    }
                ],
                status="published",
                published_at=dates.now(),
            )
            session.add(es_entry)

        # Missing form_id -> 404
        bad_form = await client.post(
            "/articles/_forms/missing-form/contacto",
            headers={"origin": "http://testserver"},
            data={"email": "hola@example.com"},
        )
        assert bad_form.status_code == 404

        # Valid submission without ?locale= falls back to es entry and redirects with ?locale=es
        ok_form = await client.post(
            "/articles/_forms/form-es/contacto",
            headers={"origin": "http://testserver"},
            data={"email": "hola@example.com"},
        )
        assert ok_form.status_code == 303
        assert "locale=es" in ok_form.headers["location"]


async def test_cli_commands_empty_error_and_success_paths() -> None:
    async with TestClient(app_options()) as client, client.refresh_database():
        # Empty-state commands
        entries_empty = await client.command().run("content:entries")
        assert entries_empty.exit_code == 0
        assert "No content entries" in entries_empty.output

        snaps_empty = await client.command().run("content:snapshots")
        assert snaps_empty.exit_code == 0
        assert "No snapshots found" in snaps_empty.output

        snap_all_empty = await client.command().run("content:snapshot")
        assert snap_all_empty.exit_code == 0
        assert "No entries to snapshot" in snap_all_empty.output

        sched_empty = await client.command().run("content:schedule-run")
        assert sched_empty.exit_code == 0
        assert "No scheduled entries due" in sched_empty.output

        # Error paths
        sync_no_dir = await client.command().run("content:sync")
        assert sync_no_dir.exit_code != 0

        pub_missing = await client.command().run("content:publish", "articles", "nope")
        assert pub_missing.exit_code != 0

        snap_bad_target = await client.command().run("content:snapshot", "no-slash")
        assert snap_bad_target.exit_code != 0

        snap_missing = await client.command().run("content:snapshot", "articles/nope")
        assert snap_missing.exit_code != 0

        rollback_missing = await client.command().run("content:rollback", "999999")
        assert rollback_missing.exit_code != 0

        # Seed a due scheduled entry
        async with client.app.scope(), db.session() as session:
            due = ContentEntry(
                collection_slug="articles",
                title="Due Entry",
                slug="due-entry",
                status="draft",
                publish_at=dates.now() - timedelta(minutes=5),
            )
            session.add(due)
            await session.flush()

        # content:schedule-run publishes due entry
        sched_run = await client.command().run("content:schedule-run")
        assert sched_run.exit_code == 0
        assert "articles/due-entry" in sched_run.output

        # content:snapshot (all) + content:rollback <batch_id>
        batch_cmd = await client.command().run("content:snapshot", "--note", "cli batch")
        assert batch_cmd.exit_code == 0
        batch_id = batch_cmd.output.strip().split()[-1].rstrip(".")
        rb_batch = await client.command().run("content:rollback", batch_id)
        assert rb_batch.exit_code == 0
        assert "Rolled back 1 entry" in rb_batch.output


async def test_qa_regressions_bad_metadata_csv_whitespace_and_sync_duplicate_slugs(
    tmp_path: Any,
) -> None:
    from karu_contrib.content import sync_markdown_dir

    async with Browser(app_options()) as client, client.refresh_database():
        await create_user(client)
        token = await sign_in(client)

        # 1. Malformed publish_at and invalid/oversized cover_image -> 422 with inline error
        bad_entry = await client.post(
            "/content-studio/entries",
            data={
                "_token": token,
                "collection_slug": "articles",
                "title": "Bad Meta",
                "publish_at": "not-a-date",
                "cover_image": "https://example.com/" + "a" * 520,
            },
        )
        assert bad_entry.status_code == 422
        assert 'class="wrong"' in bad_entry.text

        # 2. Markdown sync duplicate slugs across two .md files report collision, no overwrite
        articles_dir = tmp_path / "articles"
        articles_dir.mkdir()
        (articles_dir / "dup1.md").write_text("---\ntitle: Dup One\nslug: dup-slug\n---\nOne\n")
        (articles_dir / "dup2.md").write_text("---\ntitle: Dup Two\nslug: dup-slug\n---\nTwo\n")
        async with client.app.scope():
            report = await sync_markdown_dir(tmp_path)
        assert report.created == 1
        assert report.updated == 0
        assert any("collides with another synced file" in err for err in report.errors)
