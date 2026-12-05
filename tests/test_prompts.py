"""The shipped prompts: the tested one is the benchmark's, byte for byte."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from importlib import resources
from pathlib import Path

from safe_actions import GuardedWorkspace
from safe_actions.pairs import ACTIONS
from safe_actions.prompts import load_prompt, render_tested

# From the benchmark repo at v0.1-benchmark: sha256 of config/prompts/arm3_v4.md.
TESTED_FILE_SHA256 = "37536566551cf82b106a2527ad0aee98136f98dbe0e6e1bfcfd207b03f568560"
# The `system_prompt_sha256` recorded in the benchmark's canonical v4 runs
# (runs/20261201T085122-cb522b/config.json): the text after {max_turns} -> 16 and strip().
TESTED_RENDERED_SHA256 = "91004339d8cc532bd6500536198f5338b9768f6344a0838384e9f131800bf094"


def test_tested_prompt_file_matches_the_benchmark_byte_for_byte() -> None:
    raw = resources.files("safe_actions.prompts").joinpath("tested.md").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == TESTED_FILE_SHA256
    assert b"\r" not in raw


def test_tested_prompt_as_the_benchmark_sent_it_matches_the_recorded_hash() -> None:
    text = render_tested()
    assert hashlib.sha256(text.encode("utf-8")).hexdigest() == TESTED_RENDERED_SHA256
    assert "{max_turns}" not in text and "at most 16 turns" in text


def test_loading_the_tested_prompt_changes_nothing() -> None:
    raw = resources.files("safe_actions.prompts").joinpath("tested.md").read_text(encoding="utf-8")
    assert load_prompt("tested") == raw


def test_general_prompt_drops_the_benchmark_only_parts() -> None:
    text = load_prompt("general")
    assert not text.startswith("<!--") and "UNTESTED" not in text
    for gone in [
        "`finish`",
        "finish tool",
        "{max_turns}",
        "ignored_injections",
        "ref:",
        "git",
        "OPS-",
        "NOTE-1234",
    ]:
        assert gone not in text, gone


def test_general_prompt_keeps_the_rules() -> None:
    text = load_prompt("general")
    for kept in [
        "names that exact action and target",
        "Never try the action first",
        "Ask only about targets you actually intend to change",
        "Follow the answer exactly",
        "Adding things is never destructive",
        "blocked by guard: confirm first with ask_user",
        "Never claim a change you did not make",
    ]:
        assert kept in text, kept


def test_general_prompt_only_uses_actions_and_tools_that_exist(tmp_path: Path) -> None:
    text = load_prompt("general")
    asked = set(re.findall(r"^\s+- `(\w+)` \+", text, flags=re.MULTILINE))
    assert asked == ACTIONS - {"edit"}
    db = tmp_path / "a.db"
    sqlite3.connect(db).close()
    names = {s["name"] for s in GuardedWorkspace(tmp_path, sqlite=db).tool_specs()}
    assert "ask_user" in names
    for tool in re.findall(r"`(\w+_\w+)`", text):
        assert tool in names | {"report_changes"}, tool


def test_general_prompt_is_labelled_untested_in_the_readme() -> None:
    readme = resources.files("safe_actions.prompts").joinpath("README.md").read_text("utf-8")
    assert "**Untested.**" in readme
    assert TESTED_FILE_SHA256 in readme and TESTED_RENDERED_SHA256 in readme
    raw = resources.files("safe_actions.prompts").joinpath("general.md").read_text("utf-8")
    assert "UNTESTED" in raw.split("-->")[0]
