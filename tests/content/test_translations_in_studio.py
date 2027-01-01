"""Writing an entry in several languages in the studio."""

from __future__ import annotations

import sqlalchemy as sa
from content_app import Browser, app_options, create_user, sign_in
from karu import db
from karu.db import UniqueViolationError
from pytest import MonkeyPatch

from karu_contrib.content import ContentEntry
from karu_contrib.content.handlers import entries


async def test_an_entry_gets_a_translation_under_the_same_address() -> None:
    async with Browser(app_options()) as client, client.refresh_database():
        await create_user(client)
        token = await sign_in(client)
        form = {
            "_token": token,
            "collection_slug": "articles",
            "title": "Hello",
            "slug": "hello",
            "body_format": "markdown",
            "body_markdown": "Text",
            "action": "publish",
        }
        (await client.post("/content-studio/entries", data=form)).assert_status(303)
        async with client.app.scope(), db.session() as session:
            source = (await session.scalars(sa.select(ContentEntry))).one()
        assert source.locale == "en"

        start = f"/content-studio/entries/new?translation_of={source.id}"
        (await client.get(start)).assert_ok().assert_see("This translates")
        spanish = {**form, "title": "Hola", "locale": "ES", "translation_of": str(source.id)}
        (await client.post("/content-studio/entries", data=spanish)).assert_status(303)
        again = await client.post("/content-studio/entries", data=spanish)
        again.assert_status(422).assert_see("in this collection and language")
        wrong = await client.post("/content-studio/entries", data={**form, "locale": "e s!"})
        wrong.assert_status(422).assert_see("Enter a language code")

        edit = await client.get(f"/content-studio/entries/{source.id}/edit")
        edit.assert_see(">es</a>")
        (await client.get("/articles/hello")).assert_ok().assert_see('hreflang="es"')
        (await client.get("/articles/hello?locale=es")).assert_ok().assert_see("Hola")

        change = {**form, "action": "save", "locale": "es"}
        taken = await client.post(f"/content-studio/entries/{source.id}", data=change)
        taken.assert_status(422).assert_see("in this collection and language")
        change["locale"] = "fr"
        (await client.post(f"/content-studio/entries/{source.id}", data=change)).assert_status(303)
        async with client.app.scope(), db.session() as session:
            assert (await session.get_one(ContentEntry, source.id)).locale == "fr"


async def test_a_translation_of_a_builder_page_starts_with_its_blocks() -> None:
    async with Browser(app_options()) as client, client.refresh_database():
        await create_user(client)
        token = await sign_in(client)
        blocks = [{"id": "h1", "type": "heading", "props": {"text": "Hi"}}]
        async with client.app.scope(), db.session() as session:
            source = ContentEntry(
                collection_slug="articles",
                title="Hello",
                slug="guides/intro",
                body_format="blocks",
                blocks=blocks,
            )
            session.add(source)
            await session.flush()
            source_id = source.id

        page = await client.get(f"/content-studio/entries/new?translation_of={source_id}")
        page.assert_see(f"entry:new:articles:{source_id}")
        form = {
            "_token": token,
            "collection_slug": "articles",
            "translation_of": str(source_id),
            "title": "Hola",
            "slug": "guides/intro",
            "locale": "es",
            "body_format": "blocks",
        }
        (await client.post("/content-studio/entries", data=form)).assert_status(303)
        async with client.app.scope(), db.session() as session:
            stmt = sa.select(ContentEntry).where(ContentEntry.locale == "es")
            made = (await session.scalars(stmt)).one()
        assert (made.slug, made.blocks) == ("guides/intro", blocks)

        # A refused form keeps its own draft, and saving keeps the address that links the two.
        refused = await client.post("/content-studio/entries", data={**form, "title": ""})
        refused.assert_status(422).assert_see(f"entry:new:articles:{source_id}")
        saved = await client.post(f"/content-studio/entries/{made.id}", data=form)
        saved.assert_status(303)
        async with client.app.scope(), db.session() as session:
            assert (await session.get_one(ContentEntry, made.id)).slug == "guides/intro"


async def test_a_clash_at_the_last_moment_keeps_the_address(monkeypatch: MonkeyPatch) -> None:
    async def clash(*_: object) -> None:  # another request took the address meanwhile
        raise UniqueViolationError("taken")

    async with Browser(app_options()) as client, client.refresh_database():
        await create_user(client)
        token = await sign_in(client)
        async with client.app.scope(), db.session() as session:
            entry = ContentEntry(collection_slug="articles", title="Intro", slug="guides/intro")
            session.add(entry)
            await session.flush()
            entry_id = entry.id

        monkeypatch.setattr(entries, "sync_entry_tags", clash)
        form = {"_token": token, "title": "Intro", "slug": "guides/intro", "locale": "es"}
        refused = await client.post(f"/content-studio/entries/{entry_id}", data=form)
        refused.assert_status(422).assert_see('value="guides/intro"')


async def test_the_page_builder_links_to_the_studio() -> None:
    async with Browser(app_options()) as client, client.refresh_database():
        await create_user(client)
        await sign_in(client)
        page = (await client.get("/builder")).assert_ok()

    page.assert_see('href="/content-studio"')
