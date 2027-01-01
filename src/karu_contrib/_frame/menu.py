"""The links of a module's menu, as ``views/parts.html`` shows them."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, get_args

__all__ = ["ICONS", "Icon", "Link", "LinkGroup"]

type Icon = Literal[
    "alert",
    "box",
    "bug",
    "clock",
    "cog",
    "data",
    "file",
    "flag",
    "flow",
    "grid",
    "history",
    "home",
    "image",
    "jobs",
    "link",
    "list",
    "log",
    "mail",
    "page",
    "pen",
    "person",
    "pulse",
    "swap",
    "tag",
    "users",
]
"""The icons of ``views/parts.html`` that stand for a page."""

ICONS: tuple[str, ...] = get_args(Icon.__value__)


@dataclass(frozen=True, slots=True)
class Link:
    """One line of the menu."""

    key: str
    """Which pages it stands for, as the layout of the module names the open one."""

    label: str
    url: str
    icon: Icon


@dataclass(frozen=True, slots=True)
class LinkGroup:
    """Links under a title, which is empty for the first page."""

    label: str
    links: Sequence[Link]
