"""Database migrations for ``karu_contrib.newsletter``, oldest first."""

from __future__ import annotations

from karu.migrate import Migration
from karu.schema import Blueprint, Schema


def _define_newsletter_lists(t: Blueprint) -> None:
    t.id()
    t.string("slug", 100).unique()
    t.string("name", 120)
    t.string("description", 300).default("")
    t.boolean("is_default").default(False)
    t.boolean("is_public").default(True)
    t.integer("sort_order").default(0)
    t.string("from_name", 120).default("")
    t.string("from_email", 255).default("")
    t.string("reply_to", 255).default("")
    t.string("welcome_subject", 255).default("")
    t.text("welcome_markdown").default("")
    t.timestamps_tz()


def _define_newsletter_subscribers(t: Blueprint) -> None:
    t.id()
    t.string("email", 255).unique()
    t.string("name", 160).default("")
    t.string("status", 32).default("pending").index()
    t.string("token_hash", 64).default("").index()
    t.timestamp_tz("confirmed_at").nullable()
    t.timestamp_tz("unsubscribed_at").nullable()
    t.timestamp_tz("suppressed_at").nullable()
    t.string("suppression_reason", 255).default("")
    t.json("tags")
    t.string("source", 160).default("").index()
    t.json("custom_fields")
    t.timestamps_tz()


def _define_newsletter_list_memberships(t: Blueprint) -> None:
    t.id()
    t.big_integer("list_id").index()
    t.big_integer("subscriber_id").index()
    t.timestamps_tz()
    t.foreign("list_id", "newsletter_lists", "id", on_delete="CASCADE")
    t.foreign("subscriber_id", "newsletter_subscribers", "id", on_delete="CASCADE")
    t.unique("list_id", "subscriber_id", name="uq_newsletter_list_memberships_pair")


def _define_newsletter_issues(t: Blueprint) -> None:
    t.id()
    t.string("subject", 255)
    t.string("slug", 180).unique()
    t.string("preview_text", 300).default("")
    t.string("body_format", 16).default("markdown").index()
    t.text("body_markdown").default("")
    t.json("blocks")
    t.big_integer("list_id").nullable().index()
    t.string("segment_filter", 120).default("all")
    t.string("locale", 16).default("en").index()
    t.boolean("is_public").default(True).index()
    t.boolean("is_template").default(False).index()
    t.string("status", 32).default("draft").index()
    t.timestamp_tz("scheduled_at").nullable().index()
    t.timestamp_tz("paused_at").nullable()
    t.timestamp_tz("sent_at").nullable().index()
    t.integer("recipient_count").default(0)
    t.integer("sent_count").default(0)
    t.integer("failed_count").default(0)
    t.integer("open_count").default(0)
    t.integer("unique_open_count").default(0)
    t.integer("click_count").default(0)
    t.integer("unique_click_count").default(0)
    t.string("author_id", 128).nullable().index()
    t.string("source_ref", 255).nullable().index()
    t.timestamps_tz()
    t.foreign("list_id", "newsletter_lists", "id", on_delete="SET NULL")


def _define_newsletter_deliveries(t: Blueprint) -> None:
    t.id()
    t.big_integer("issue_id").index()
    t.big_integer("subscriber_id").index()
    t.string("email", 255)
    t.string("status", 32).default("queued").index()
    t.integer("attempts").default(0)
    t.timestamp_tz("next_attempt_at").nullable().index()
    t.timestamp_tz("sent_at").nullable()
    t.timestamp_tz("opened_at").nullable()
    t.integer("open_count").default(0)
    t.timestamp_tz("clicked_at").nullable()
    t.integer("click_count").default(0)
    t.string("error", 500).default("")
    t.timestamps_tz()
    t.foreign("issue_id", "newsletter_issues", "id", on_delete="CASCADE")
    t.foreign("subscriber_id", "newsletter_subscribers", "id", on_delete="CASCADE")
    t.unique("issue_id", "subscriber_id", name="uq_newsletter_deliveries_issue_sub")


def _define_newsletter_clicks(t: Blueprint) -> None:
    t.id()
    t.big_integer("delivery_id").index()
    t.big_integer("issue_id").index()
    t.string("url", 2000)
    t.timestamp_tz("clicked_at").index()
    t.timestamps_tz()
    t.foreign("delivery_id", "newsletter_deliveries", "id", on_delete="CASCADE")
    t.foreign("issue_id", "newsletter_issues", "id", on_delete="CASCADE")


async def _create_newsletter(schema: Schema) -> None:
    await schema.create("newsletter_lists", _define_newsletter_lists)
    await schema.create("newsletter_subscribers", _define_newsletter_subscribers)
    await schema.create("newsletter_list_memberships", _define_newsletter_list_memberships)
    await schema.create("newsletter_issues", _define_newsletter_issues)
    await schema.create("newsletter_deliveries", _define_newsletter_deliveries)
    await schema.create("newsletter_clicks", _define_newsletter_clicks)


MIGRATIONS: tuple[Migration, ...] = (
    Migration(name="newsletter_0001_create_newsletter", up=_create_newsletter),
)
