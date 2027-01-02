"""Optional ``karu_contrib.pages`` integration for visual block issues and the signup block."""

from __future__ import annotations

from typing import Any

from karu import Registrar, services_of
from karu.i18n import gettext as _
from markupsafe import Markup

from karu_contrib.newsletter.markdown import extract_blocks_text, render_markdown
from karu_contrib.newsletter.urls import address

__all__ = [
    "pages_available",
    "register_pages_component",
    "render_blocks_html",
]


def pages_available() -> bool:
    """Return True when ``karu_contrib.pages.PagesPackage`` is registered on the active app."""
    try:
        from karu_contrib.pages.settings import Settings as PagesSettings
    except ImportError:
        return False
    try:
        services_of(PagesSettings)
    except LookupError:
        return False
    return True


def _render_newsletter_signup(ctx: Any) -> Markup:
    heading = str(ctx.props.get("heading") or _("Subscribe to the newsletter")).strip()
    description = str(
        ctx.props.get("description") or _("Get new updates delivered straight to your inbox.")
    ).strip()
    button_label = str(ctx.props.get("button_label") or _("Subscribe")).strip()
    list_slug = str(ctx.props.get("list_slug") or "").strip()
    action = address("public.subscribe")
    list_input = (
        Markup('<input type="hidden" name="lists" value="{}">').format(list_slug)
        if list_slug
        else Markup("")
    )
    return Markup(
        '<section class="kp-form-block kn-block-newsletter">'
        '<h2 class="kp-form-heading">{heading}</h2>'
        '<p class="kp-form-desc">{description}</p>'
        '<form class="kp-public-form" method="post" action="{action}">'
        "{list_input}"
        '<div class="kp-hp-field" aria-hidden="true">'
        '<input type="text" name="website" tabindex="-1" autocomplete="off">'
        "</div>"
        '<div class="kp-form-field">'
        '<label for="{block}-email">{email_label}</label>'
        '<input id="{block}-email" type="email" name="email" required autocomplete="email" '
        'placeholder="{email_hint}">'
        "</div>"
        '<div class="kp-form-field">'
        '<label for="{block}-name">{name_label}</label>'
        '<input id="{block}-name" type="text" name="name" autocomplete="name">'
        "</div>"
        '<button class="kp-btn kp-btn-primary" type="submit">{button}</button>'
        "</form>"
        "</section>"
    ).format(
        block=f"kn-{ctx.block_id}",
        heading=heading,
        description=description,
        action=action,
        list_input=list_input,
        email_hint=_("you@example.com"),
        email_label=_("Email address"),
        name_label=_("Name (optional)"),
        button=button_label,
    )


def register_pages_component(r: Registrar) -> None:
    """Register the ``newsletter-signup`` Page Builder component when ``pages`` is available."""
    try:
        from karu_contrib.pages import Component, Prop
        from karu_contrib.pages import extend as extend_pages
    except ImportError:
        return

    component = Component(
        type="newsletter-signup",
        label="Newsletter Signup",
        category="Newsletter",
        icon="mail",
        props=(
            Prop("heading", "Heading", kind="text", default="Subscribe to the newsletter"),
            Prop(
                "description",
                "Description",
                kind="textarea",
                default="Get new updates delivered straight to your inbox.",
            ),
            Prop("button_label", "Button label", kind="text", default="Subscribe"),
            Prop("list_slug", "List slug (optional)", kind="text", default=""),
        ),
        render=_render_newsletter_signup,
        cache=True,
    )
    extend_pages(r).component(component)


async def render_blocks_html(
    blocks: list[dict[str, Any]],
    *,
    locale: str = "en",
    absolute: bool = False,
) -> Markup:
    """Render Page Builder ``blocks`` when ``pages`` is registered, else Markdown fallback."""
    if not blocks:
        return Markup("")
    if pages_available():
        from karu_contrib.pages import render_blocks
        from karu_contrib.pages.settings import Settings as PagesSettings

        pages_settings = services_of(PagesSettings)
        return await render_blocks(blocks, registry=pages_settings.registry, locale=locale)
    return render_markdown(extract_blocks_text(blocks), absolute=absolute)
