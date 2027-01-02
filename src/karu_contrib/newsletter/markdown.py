"""Safe Markdown renderer for newsletter issues (HTML + plain text) and block text extraction.

CommonMark with tables, parsed by ``markdown-it-py``. Raw HTML is escaped, and every link and
image URL is validated so ``javascript:`` and other unsafe schemes are rejected.
"""

from __future__ import annotations

import itertools
import re
from typing import Any

from markdown_it import MarkdownIt
from markdown_it.rules_block import StateBlock, table
from markdown_it.rules_core import StateCore
from markdown_it.token import Token
from markupsafe import Markup

from karu_contrib.newsletter.urls import on_app_url, safe_url

__all__ = ["extract_blocks_text", "render_markdown", "strip_markdown"]

_LANGUAGE_RE = re.compile(r"[A-Za-z0-9_+-]+")
_PICTURE_PREFIXES = ("http://", "https://", "/")
_BOLD_RE = re.compile(r"(\*\*(?!\s)[^*\n]+(?<!\s)\*\*)")
_MAIL_STYLES = {
    "link_open": "color:inherit;text-decoration:underline",
    "image": "max-width:100%;height:auto",
    "table_open": "border-collapse:collapse;max-width:100%;font-size:14px",
    "th_open": "border:1px solid rgba(128,128,128,0.45);padding:4px 6px;"
    "word-break:normal;overflow-wrap:break-word",
    "td_open": "border:1px solid rgba(128,128,128,0.45);padding:4px 6px;"
    "word-break:normal;overflow-wrap:break-word",
    "fence": "white-space:pre-wrap",
    "blockquote_open": "margin:16px 0;padding:4px 16px;border-radius:8px;"
    "background:rgba(128,128,128,0.12)",
}
_MAX_CELLS = 5000
_LONG_WORD_RE = re.compile(r"\S{20}")


def _bounded_table(state: StateBlock, start: int, end: int, silent: bool) -> bool:
    used = state.env.get("cells", 0)
    if used > _MAX_CELLS:
        return False
    before = len(state.tokens)
    found = table(state, start, end, silent)
    if found and not silent:
        used += sum(token.type in ("th_open", "td_open") for token in state.tokens[before:])
        state.env["cells"] = used
        if used > _MAX_CELLS:
            del state.tokens[before:]
            state.line = start
            return False
    return found


def _keep_bold(state: StateCore) -> None:
    for token in state.tokens:
        if token.type == "inline" and token.children:
            children: list[Token] = []
            autolink = False
            for child in token.children:
                if child.type in ("link_open", "link_close"):
                    autolink = child.type == "link_open" and child.markup == "autolink"
                children += [child] if autolink else _bold_parts(child)
            token.children = children


def _bold_parts(token: Token) -> list[Token]:
    if token.type != "text" or "**" not in token.content:
        return [token]
    parts: list[Token] = []
    for index, piece in enumerate(_BOLD_RE.split(token.content)):
        text = Token("text", "", 0)
        text.content = piece[2:-2] if index % 2 else piece
        if index % 2:
            parts += [Token("strong_open", "strong", 1), text, Token("strong_close", "strong", -1)]
        elif piece:
            parts.append(text)
    return parts


def _make_safe(state: StateCore) -> None:
    absolute = bool(state.env.get("absolute"))
    for token in state.tokens:
        if token.type in ("heading_open", "heading_close"):
            token.tag = f"h{max(2, min(4, int(token.tag[1:])))}"
        elif token.type in ("th_open", "td_open") and (style := token.attrGet("style")):
            token.attrs = {"align": str(style).removeprefix("text-align:")}
        elif token.type == "fence":
            words = token.info.split()
            token.info = words[0] if words and _LANGUAGE_RE.fullmatch(words[0]) else ""
        elif token.type == "inline" and token.children:
            token.children = _safe_inline(token.children, absolute)
        if absolute:
            _style_for_mail(token)
    if absolute:
        _break_long_cells(state.tokens)


def _break_long_cells(tokens: list[Token]) -> None:
    for cell, text in itertools.pairwise(tokens):
        shown = " ".join(child.content for child in text.children or [])
        if cell.type in ("th_open", "td_open") and _LONG_WORD_RE.search(shown):
            cell.attrSet("style", f"{cell.attrGet('style')};overflow-wrap:anywhere")


def _style_for_mail(token: Token) -> None:
    if style := _MAIL_STYLES.get(token.type):
        token.attrSet("style", style)


def _safe_inline(tokens: list[Token], absolute: bool) -> list[Token]:
    kept: list[Token] = []
    dropped_links: list[bool] = []
    for token in tokens:
        if token.type == "link_open":
            url = safe_url(str(token.attrGet("href") or ""))
            dropped_links.append(not url)
            if not url:
                continue
            token.attrSet("href", _on_site(url, absolute))
            if url.startswith("http"):
                token.attrSet("target", "_blank")
                token.attrSet("rel", "noopener noreferrer")
        elif token.type == "link_close":
            if dropped_links.pop():
                continue
        elif token.type == "image":
            url = safe_url(str(token.attrGet("src") or ""))
            if not url or not url.lower().startswith(_PICTURE_PREFIXES):
                alt = Token("text", "", 0)
                alt.content = _plain_inline(token.children or [])
                kept.append(alt)
                continue
            token.attrSet("src", _on_site(url, absolute))
            token.attrSet("loading", "lazy")
        if absolute:
            _style_for_mail(token)
        kept.append(token)
    return kept


def _on_site(url: str, absolute: bool) -> str:
    return on_app_url(url) if absolute and url.startswith("/") else url


def _parser() -> MarkdownIt:
    options = {"html": False, "xhtmlOut": False, "maxNesting": 50}
    parser = MarkdownIt("commonmark", options).enable("table")
    parser.block.ruler.at("table", _bounded_table, {"alt": ["paragraph"]})
    parser.disable(["code", "lheading"])
    parser.disable("reference")
    parser.validateLink = lambda url: True
    parser.normalizeLink = lambda url: url
    parser.core.ruler.before("text_join", "karu_bold", _keep_bold)
    parser.core.ruler.push("karu_safe", _make_safe)
    return parser


_MARKDOWN = _parser()


def render_markdown(text: str, *, absolute: bool = False) -> Markup:
    """Render safe Markdown into semantic HTML ``Markup``."""
    if not text or not text.strip():
        return Markup("")
    html = _MARKDOWN.render(text.replace("\x00", ""), {"absolute": absolute})
    return Markup(html.rstrip("\n"))  # noqa: S704 - HTML in text is escaped by markdown-it


def strip_markdown(text: str, *, absolute: bool = False) -> str:
    """Return a clean plain-text version of ``text`` for emails and summaries."""
    if not text:
        return ""
    out: list[str] = []
    cells = 0
    for token in _MARKDOWN.parse(text.replace("\x00", ""), {"absolute": absolute}):
        if token.type == "inline":
            out.append(_plain_inline(token.children or []))
        elif token.type == "fence":
            out.append(token.content + "\n")
        elif token.type == "list_item_open":
            out.append(f"{token.info}{token.markup} " if token.info else "- ")
        elif token.type == "tr_open":
            cells = 0
        elif token.type in ("th_open", "td_open"):
            out.append(" | " if cells else "")
            cells += 1
        elif token.type == "tr_close" or (token.type == "paragraph_close" and token.hidden):
            out.append("\n")
        elif token.type in ("paragraph_close", "heading_close", "table_close"):
            out.append("\n\n")
    return re.sub(r"\n{3,}", "\n\n", "".join(out)).strip()


def _plain_inline(tokens: list[Token]) -> str:
    out: list[str] = []
    links: list[str] = []
    for token in tokens:
        if token.type in ("text", "text_special", "code_inline"):
            out.append(token.content)
        elif token.type == "image":
            out.append(_plain_inline(token.children or []))
        elif token.type in ("softbreak", "hardbreak"):
            out.append("\n")
        elif token.type == "link_open":
            links.append(str(token.attrGet("href")))
        elif token.type == "link_close":
            out.append(f" ({links.pop()})")
    return "".join(out)


def extract_blocks_text(blocks: list[dict[str, Any]]) -> str:
    """Extract readable plain text / Markdown snippets from Page Builder blocks."""
    lines: list[str] = []
    for block in blocks:
        raw_props = block.get("props")
        props: dict[str, Any] = raw_props if isinstance(raw_props, dict) else {}
        for key in ("heading", "title", "text", "body", "subtitle", "quote"):
            val = props.get(key)
            if isinstance(val, str) and val.strip():
                lines.append(val.strip())
        raw_slots = block.get("slots")
        slots: dict[str, Any] = raw_slots if isinstance(raw_slots, dict) else {}
        for slot_blocks in slots.values():
            if isinstance(slot_blocks, list):
                nested = extract_blocks_text(slot_blocks)
                if nested:
                    lines.append(nested)
    return "\n\n".join(lines)
