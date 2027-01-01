"""Newsletter list / topic management handlers in the Studio."""

from __future__ import annotations

import sqlalchemy as sa
from karu import db
from karu.db import NotFoundError, UniqueViolationError
from karu.i18n import gettext as _
from karu.view import view
from karu.web import Request, Response, redirect

from karu_contrib.newsletter.lists import list_all_lists, list_subscriber_counts
from karu_contrib.newsletter.menu import studio_nav
from karu_contrib.newsletter.models import NewsletterList
from karu_contrib.newsletter.urls import address, clean_slug, parse_positive_int64


async def index(request: Request) -> Response:
    """List all newsletter lists with confirmed subscriber counts."""
    lists = await list_all_lists()
    counts = await list_subscriber_counts()
    return view(
        "newsletter::studio/lists_index",
        {
            **studio_nav(request, "lists"),
            "lists": lists,
            "list_counts": counts,
        },
    )


async def create(request: Request) -> Response:
    """Show the new list form."""
    return view(
        "newsletter::studio/list_form",
        {
            **studio_nav(request, "lists"),
            "item": None,
            "errors": {},
            "form_action": address("lists.store"),
        },
    )


async def store(request: Request) -> Response:
    """Create a new newsletter list."""
    form = await request.form()
    name = str(form.get("name") or "").strip()[:120]
    raw_slug = str(form.get("slug") or "").strip()
    description = str(form.get("description") or "").strip()[:300]
    is_default = bool(form.get("is_default"))
    is_public = bool(form.get("is_public"))
    slug_val = clean_slug(raw_slug or name, limit=100)

    errors: dict[str, str] = {}
    if not name:
        errors["name"] = _("Name is required.")
    if not slug_val:
        errors["slug"] = _("Slug is required.")
    if errors:
        return view(
            "newsletter::studio/list_form",
            {
                **studio_nav(request, "lists"),
                "item": None,
                "submitted": {
                    "name": name,
                    "slug": raw_slug,
                    "description": description,
                    "is_default": is_default,
                    "is_public": is_public,
                },
                "errors": errors,
                "form_action": address("lists.store"),
            },
            status=422,
        )

    try:
        async with db.session() as session:
            session.add(
                NewsletterList(
                    slug=slug_val,
                    name=name,
                    description=description,
                    is_default=is_default,
                    is_public=is_public,
                )
            )
            await session.flush()
    except UniqueViolationError:
        return view(
            "newsletter::studio/list_form",
            {
                **studio_nav(request, "lists"),
                "item": None,
                "submitted": {
                    "name": name,
                    "slug": slug_val,
                    "description": description,
                    "is_default": is_default,
                    "is_public": is_public,
                },
                "errors": {"slug": _("A list with this slug already exists.")},
                "form_action": address("lists.store"),
            },
            status=422,
        )

    request.session.flash("newsletter_notice", _("List created."))
    return redirect(address("lists.index"), status=303)


async def edit(request: Request) -> Response:
    """Show the edit form for an existing list."""
    list_id = parse_positive_int64(request, "list", _("List not found."))
    async with db.session(read_only=True) as session:
        item = await session.get(NewsletterList, list_id)
        if item is None:
            raise NotFoundError(_("List not found."))
    return view(
        "newsletter::studio/list_form",
        {
            **studio_nav(request, "lists"),
            "item": item,
            "errors": {},
            "form_action": address("lists.update", item.id),
        },
    )


async def update(request: Request) -> Response:
    """Update an existing list."""
    list_id = parse_positive_int64(request, "list", _("List not found."))
    form = await request.form()
    name = str(form.get("name") or "").strip()[:120]
    raw_slug = str(form.get("slug") or "").strip()
    description = str(form.get("description") or "").strip()[:300]
    is_default = bool(form.get("is_default"))
    is_public = bool(form.get("is_public"))
    slug_val = clean_slug(raw_slug or name, limit=100)

    async with db.session() as session:
        item = await session.get(NewsletterList, list_id, with_for_update=True)
        if item is None:
            raise NotFoundError(_("List not found."))
        errors: dict[str, str] = {}
        if not name:
            errors["name"] = _("Name is required.")
        if not slug_val:
            errors["slug"] = _("Slug is required.")
        if not errors and slug_val != item.slug:
            dupe = await session.scalar(
                sa.select(NewsletterList.id).where(
                    NewsletterList.slug == slug_val, NewsletterList.id != list_id
                )
            )
            if dupe is not None:
                errors["slug"] = _("A list with this slug already exists.")
        if errors:
            return view(
                "newsletter::studio/list_form",
                {
                    **studio_nav(request, "lists"),
                    "item": item,
                    "submitted": {
                        "name": name,
                        "slug": raw_slug,
                        "description": description,
                        "is_default": is_default,
                        "is_public": is_public,
                    },
                    "errors": errors,
                    "form_action": address("lists.update", item.id),
                },
                status=422,
            )
        item.name = name
        item.slug = slug_val
        item.description = description
        item.is_default = is_default
        item.is_public = is_public
        await session.flush()

    request.session.flash("newsletter_notice", _("List updated."))
    return redirect(address("lists.index"), status=303)


async def confirm_delete(request: Request) -> Response:
    """Show delete confirmation for a list."""
    list_id = parse_positive_int64(request, "list", _("List not found."))
    async with db.session(read_only=True) as session:
        item = await session.get(NewsletterList, list_id)
        if item is None:
            raise NotFoundError(_("List not found."))
    return view(
        "newsletter::studio/confirm_delete",
        {
            **studio_nav(request, "lists"),
            "heading": _("Delete list"),
            "message": _(
                "Delete '{name}'? Subscribers remain subscribed to the newsletter."
            ).format(name=item.name),
            "delete_action": address("lists.destroy", item.id),
            "cancel_url": address("lists.index"),
        },
    )


async def destroy(request: Request) -> Response:
    """Delete a list."""
    list_id = parse_positive_int64(request, "list", _("List not found."))
    async with db.session() as session:
        item = await session.get(NewsletterList, list_id)
        if item is None:
            raise NotFoundError(_("List not found."))
        await session.delete(item)
        await session.flush()
    request.session.flash("newsletter_notice", _("List deleted."))
    return redirect(address("lists.index"), status=303)
