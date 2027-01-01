"""What the pages of every module share: the style of the frame, the menu and its icons.

It is private to ``karu_contrib``, which ships its modules together, so that one menu doesn't get
five copies. An app's own pages start from Karu's brand tokens instead.
"""

from __future__ import annotations

from pathlib import Path

from karu import Registrar

from karu_contrib._frame.menu import ICONS, Icon, Link, LinkGroup

__all__ = ["ICONS", "Icon", "Link", "LinkGroup", "add_frame"]

_HERE = Path(__file__).parent


def add_frame(r: Registrar, module: str) -> None:
    """Add the frame under the name of a module, such as ``admin_frame``.

    Names that a package adds to an app begin with its own, so each module serves the files itself.
    """
    name = f"{module}_frame"
    r.views(name, _HERE / "views")
    r.vendor_assets(name, _HERE / "assets")
    r.translations(_HERE / "locales")
