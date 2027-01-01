"""The menu and the style that the modules share."""

from __future__ import annotations

import re

import pytest

import karu_contrib._frame as frame
from karu_contrib._frame import ICONS

VIEWS = frame._HERE / "views" / "parts.html"


def test_every_icon_of_a_link_is_drawn() -> None:
    drawn = re.findall(r'^  "(\w+)": "M', VIEWS.read_text(encoding="utf-8"), re.M)
    assert set(ICONS) <= set(drawn)


@pytest.mark.parametrize("language", ["ar", "es"])
def test_every_text_is_translated(language: str) -> None:
    texts = set(re.findall(r'_\(["\'](.+?)["\']\)', VIEWS.read_text(encoding="utf-8")))
    catalogue = (frame._HERE / "locales" / language / "LC_MESSAGES/messages.po").read_text("utf-8")
    assert texts == set(re.findall(r'^msgid "(.+)"$', catalogue, re.M))
