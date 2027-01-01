"""The menu and the style that the modules share."""

from __future__ import annotations

import re

import pytest

import karu_contrib._frame as frame
from karu_contrib._frame import ICONS

VIEWS = frame._HERE / "views"


def test_every_icon_of_a_link_is_drawn() -> None:
    drawn = re.findall(r'^  "(\w+)": "M', (VIEWS / "parts.html").read_text("utf-8"), re.M)
    assert set(ICONS) <= set(drawn)


@pytest.mark.parametrize("language", ["ar", "es"])
def test_every_text_is_translated(language: str) -> None:
    files = (*VIEWS.glob("*.html"), *frame._HERE.glob("*.py"))
    source = "".join(file.read_text("utf-8") for file in files)
    texts = set(re.findall(r'\b_\(["\'](.+?)["\'][,)]', source))
    catalogue = (frame._HERE / "locales" / language / "LC_MESSAGES/messages.po").read_text("utf-8")
    assert texts == set(re.findall(r'^msgid "(.+)"$', catalogue, re.M))
