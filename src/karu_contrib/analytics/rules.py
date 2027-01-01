"""Authorization rule helpers for ``karu_contrib.analytics``."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from karu.auth import Ability, Decision

__all__ = ["Rule", "ability", "anyone", "no_one"]

type Rule = Callable[..., bool | Decision | Awaitable[bool | Decision]]
"""Predicate checking whether a signed-in user may view or manage analytics."""


def anyone(*_: Any) -> bool:
    """Allow every signed-in user."""
    return True


def no_one(*_: Any) -> bool:
    """Deny everyone. Default outside local development when no rule is given."""
    return False


def ability(rule: Rule) -> Ability[Any]:
    """Wrap ``rule`` as a Karu ``Ability`` if it is not one already."""
    return rule if isinstance(rule, Ability) else Ability(rule)
