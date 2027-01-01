"""Reads the menu of the admin panel from its pages."""

from __future__ import annotations

import re

_LINK = re.compile(r'<a href="([^"]*)"( aria-current="page")?><svg.*?</svg><span>([^<]*)</span>')


def menu_links(html: str) -> dict[str, str]:
    """Return the address of each link in the menu, by its text."""
    return {text: url for url, _open, text in _LINK.findall(html)}


def open_links(html: str) -> dict[str, str]:
    """Return the links that are marked as the open page, which the bar of a phone repeats."""
    return {text: url for url, is_open, text in _LINK.findall(html) if is_open}
