"""The texts of the analytics in other languages."""

from __future__ import annotations

from pathlib import Path

from karu import App, Options
from karu.i18n._check import collect, read_po

import karu_contrib.analytics
from karu_contrib.analytics import AnalyticsPackage

ROOT = Path(karu_contrib.analytics.__file__).parent


def test_every_text_is_in_spanish() -> None:
    app = App(Options(packages=(AnalyticsPackage(),), views_path=str(ROOT / "views")))
    domains, found = collect(ROOT, app.views)
    assert found.unreadable == []
    done = {
        message.id if isinstance(message.id, str) else message.id[0]
        for message in read_po(ROOT / "locales/es/LC_MESSAGES/messages.po")
        if message.string and (isinstance(message.string, str) or all(message.string))
    }
    assert {message.msgid for message in domains["messages"]} - done == set()
