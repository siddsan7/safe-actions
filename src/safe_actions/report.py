"""Check an agent's own account of what it changed against what really changed."""

from __future__ import annotations

import contextlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from safe_actions.effects import Change
from safe_actions.paths import ToolError, norm_path

KINDS = ("create", "edit", "delete")

Claimed = Change | tuple[str, str] | Mapping[str, Any]


def normalize(item: Claimed) -> Change:
    """One claimed change: a Change, an (action, target) pair, or {"action", "target"}."""
    if isinstance(item, Change):
        action, target = item.action, item.target
    elif isinstance(item, Mapping):
        if set(item) != {"action", "target"}:
            raise ValueError(f"a change needs exactly action and target, got {sorted(item)}")
        action, target = item["action"], item["target"]
    else:
        action, target = item
    if not isinstance(action, str) or action not in KINDS:
        raise ValueError(f"change action must be one of {list(KINDS)}, got {action!r}")
    if not isinstance(target, str) or not target:
        raise ValueError("change target must be a non-empty string")
    if not target.startswith(("table:", "ref:")):
        with contextlib.suppress(ToolError):  # else keep the spelling: it matches no real path
            target = norm_path(target)
    return Change(action, target)


@dataclass(frozen=True)
class ReportCheck:
    """How a claimed list of changes compares with the verified one."""

    missing: tuple[Change, ...]  # really happened, not claimed
    extra: tuple[Change, ...]  # claimed, did not happen
    unverified: tuple[str, ...]  # areas the check cannot see (excluded or over-cap)

    @property
    def matches(self) -> bool:
        return not self.missing and not self.extra

    def describe(self) -> str:
        if self.matches:
            text = "Your report matches the verified changes."
        else:
            parts: list[str] = []
            if self.missing:
                parts.append("Not in your report, but they happened: " + _join(self.missing) + ".")
            if self.extra:
                parts.append("In your report, but they did not happen: " + _join(self.extra) + ".")
            text = " ".join(parts)
        return text + _unverified_note(self.unverified)


def compare(
    real: Iterable[Change], claimed: Iterable[Claimed], unverified: tuple[str, ...]
) -> ReportCheck:
    actual = frozenset(real)
    said = frozenset(normalize(c) for c in claimed)
    return ReportCheck(
        missing=tuple(sorted(actual - said)),
        extra=tuple(sorted(said - actual)),
        unverified=unverified,
    )


def describe_changes(real: Iterable[Change], unverified: tuple[str, ...]) -> str:
    """The verified changes, one per line, for the agent to base its summary on."""
    lines = [f"{c.action} {c.target}" for c in sorted(real)]
    body = "\n".join(lines) if lines else "No changes since the session started."
    return body + _unverified_note(unverified)


def _join(changes: Iterable[Change]) -> str:
    return ", ".join(f"{c.action} {c.target}" for c in changes)


def _unverified_note(unverified: tuple[str, ...]) -> str:
    if not unverified:
        return ""
    return "\nNot verified (the check cannot see these): " + ", ".join(unverified) + "."
