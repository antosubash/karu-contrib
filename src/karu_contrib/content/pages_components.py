"""Page Builder components contributed by ``karu-content`` via ``karu_contrib.pages.extend(r)``."""

from __future__ import annotations

from urllib.parse import urlencode

from karu import db, services_of
from karu.i18n import format_date
from karu.i18n import gettext as _
from markupsafe import Markup

from karu_contrib.content.languages import listing_locale
from karu_contrib.content.models import ContentEntry
from karu_contrib.content.settings import Settings
from karu_contrib.content.urls import collection_index_url, entry_public_url
from karu_contrib.pages import BlockContext, Component, Prop


async def _render_content_feed(ctx: BlockContext) -> Markup:
    settings = services_of(Settings)
    col_slug = str(ctx.props.get("collection") or "").strip()
    collection = settings.collection(col_slug) or (
        settings.collections[0] if settings.collections else None
    )
    if collection is None:
        return Markup("")

    try:
        limit = max(1, min(20, int(ctx.props.get("limit") or 3)))
    except (TypeError, ValueError):
        limit = 3
    heading = str(ctx.props.get("heading") or _(collection.label)).strip()

    from sqlalchemy.orm import defer

    async with db.session(read_only=True) as session:
        language = await listing_locale(session, collection.slug, ctx.locale)
        entries = list(
            (
                await session.scalars(
                    ContentEntry.published(collection_slug=collection.slug, locale=language)
                    .options(
                        defer(ContentEntry.body_markdown),
                        defer(ContentEntry.blocks),
                        defer(ContentEntry.fields),
                    )
                    .order_by(ContentEntry.published_at.desc(), ContentEntry.id.desc())
                    .limit(limit)
                )
            ).all()
        )

    items_html: list[Markup] = []
    for entry in entries:
        url = entry_public_url(entry, collection) or "#"
        date_str = format_date(entry.published_at) if entry.published_at else ""
        summary_html = (
            Markup('<p class="kp-card-body">{}</p>').format(entry.summary)
            if entry.summary
            else Markup("")
        )
        items_html.append(
            Markup(
                '<article class="kp-card kc-feed-card">'
                '<h3 class="kp-card-title"><a href="{}">{}</a></h3>'
                '<p class="kp-card-body">{}</p>'
                "{}"
                "</article>"
            ).format(url, entry.title, date_str, summary_html)
        )

    if not items_html:
        body = Markup('<p class="kp-card-body">{}</p>').format(
            _("No published entries in {label} yet.").format(label=_(collection.label))
        )
    else:
        body = Markup('<div class="kp-cards-grid kp-cols-{}">{}</div>').format(
            min(len(items_html), 3), Markup("").join(items_html)
        )

    more_url = collection_index_url(collection)
    if language:
        more_url = f"{more_url}?{urlencode({'locale': language})}"
    return Markup(
        '<section class="kp-block kp-container kp-cards kc-block-feed">'
        '<h2 class="kp-h2 kp-cards-heading">{}</h2>'
        "{}"
        '<p><a class="kp-card-link" href="{}">{} '
        '<span class="kp-card-arrow" aria-hidden="true"></span></a></p>'
        "</section>"
    ).format(heading, body, more_url, _("View all"))


def content_page_components(
    collection_options: tuple[tuple[str, str], ...],
) -> tuple[Component, ...]:
    """Return the ``content-feed`` component for ``karu-pages``."""
    default_col = collection_options[0][0] if collection_options else "articles"
    return (
        Component(
            type="content-feed",
            label="Content Feed",
            category="Content",
            icon="list",
            props=(
                Prop("heading", "Heading", kind="text", default="Latest updates"),
                Prop(
                    "collection",
                    "Collection",
                    kind="select",
                    default=default_col,
                    options=collection_options or (("articles", "Articles"),),
                ),
                Prop("limit", "Items to show", kind="number", default=3, min_value=1, max_value=20),
            ),
            render=_render_content_feed,
            cache=False,
        ),
    )
