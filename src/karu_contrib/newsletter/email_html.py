"""Email-safe inline style transformer for Visual Page Builder blocks.

Major email clients (Gmail, Outlook, Apple Mail) strip external stylesheets and
CSS custom properties. ``inline_email_styles`` maps ``kp-*`` Page Builder
classes onto clean, email-safe inline styles so visual newsletter issues look
polished inside email inboxes as well as the web archive.
"""

from __future__ import annotations

import re

__all__ = ["inline_email_styles"]

_CLASS_STYLES: dict[str, str] = {
    "kp-hero": (
        "background:#0b6072;color:#ffffff;padding:32px 24px;border-radius:12px;"
        "margin:0 0 20px 0;text-align:left;"
    ),
    "kp-hero-title": (
        "margin:0 0 12px 0;font-size:28px;line-height:1.2;font-weight:700;color:#ffffff;"
    ),
    "kp-hero-sub": "margin:0 0 20px 0;font-size:16px;line-height:1.5;color:#e6f4f7;",
    "kp-hero-actions": "margin:16px 0 0 0;",
    "kp-btn": (
        "display:inline-block;padding:10px 18px;border-radius:8px;font-weight:600;"
        "font-size:15px;text-decoration:none;margin:0 10px 8px 0;"
    ),
    "kp-btn-primary": "background:#ffffff;color:#0b6072;border:1px solid #ffffff;",
    "kp-btn-secondary": "background:transparent;color:#ffffff;border:1px solid #b6dce4;",
    "kp-richtext": "margin:0 0 20px 0;font-size:16px;line-height:1.65;color:#111827;",
    "kp-quote": (
        "margin:20px 0;padding:12px 18px;border-left:4px solid #0b6072;"
        "color:#374151;font-style:italic;"
    ),
    "kp-card": (
        "border:1px solid #e5e7eb;border-radius:10px;padding:18px;margin:0 0 16px 0;"
        "background:#ffffff;"
    ),
    "kp-banner": (
        "background:#ecf6f8;border:1px solid #cde5ea;border-radius:10px;"
        "padding:18px 20px;margin:0 0 20px 0;color:#10201f;"
    ),
    "kp-cta": (
        "background:#f3f6f6;border:1px solid #d5dfe0;border-radius:12px;"
        "padding:24px;margin:0 0 20px 0;text-align:center;"
    ),
}

_TAG_WITH_CLASS_RE = re.compile(
    r"<(?P<tag>[a-zA-Z0-9]+)(?P<attrs>[^>]*?)\bclass=(?P<q>['\"])(?P<cls>[^'\"]+)(?P=q)(?P<rest>[^>]*)>",
    re.DOTALL,
)
_STYLE_ATTR_RE = re.compile(r"""\bstyle=(['"])(.*?)\1""", re.DOTALL | re.IGNORECASE)
_SVG_RE = re.compile(r"<svg\b[^>]*>.*?</svg>", re.DOTALL | re.IGNORECASE)


def inline_email_styles(html_body: str) -> str:
    """Attach email-safe inline styles to known ``kp-*`` Page Builder elements."""
    if not html_body or "kp-" not in html_body:
        return html_body

    # Decorative inline SVGs (such as hero kolams) are stripped/broken by most email clients
    cleaned = _SVG_RE.sub("", html_body)

    def _inject(match: re.Match[str]) -> str:
        tag = match.group("tag")
        attrs = match.group("attrs")
        q = match.group("q")
        cls = match.group("cls")
        rest = match.group("rest")
        tokens = cls.split()
        added = "".join(_CLASS_STYLES[t] for t in tokens if t in _CLASS_STYLES)
        if not added:
            return match.group(0)

        full_attrs = f"{attrs}class={q}{cls}{q}{rest}"
        style_match = _STYLE_ATTR_RE.search(full_attrs)
        if style_match:
            existing = style_match.group(2).rstrip(";")
            merged = f"{added}{existing};" if existing else added
            full_attrs = (
                full_attrs[: style_match.start()]
                + f'style="{merged}"'
                + full_attrs[style_match.end() :]
            )
            return f"<{tag}{full_attrs}>"
        return f'<{tag}{full_attrs} style="{added}">'

    return _TAG_WITH_CLASS_RE.sub(_inject, cleaned)
