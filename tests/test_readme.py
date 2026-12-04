"""The README quickstart and the example script run as written, and print what the README says."""

from __future__ import annotations

import re
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


def block(text: str, lang: str) -> str:
    found = re.search(rf"```{lang}\n(.*?)```", text, re.DOTALL)
    assert found, f"no {lang} block in the README"
    return found.group(1)


def test_quickstart_runs_and_prints_what_the_readme_shows(
    capsys: pytest.CaptureFixture[str],
) -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    exec(compile(block(readme, "python"), "README.md", "exec"), {"__name__": "__readme__"})  # noqa: S102
    assert capsys.readouterr().out == block(readme, "text")


def test_example_runs_offline(capsys: pytest.CaptureFixture[str]) -> None:
    runpy.run_path(str(ROOT / "examples" / "guarded_agent.py"), run_name="__main__")
    out = capsys.readouterr().out
    assert "blocked by guard: confirm first with ask_user (delete data/customers.csv)" in out
    assert "Yes, go ahead with: build.log. No, leave these alone: data/customers.csv." in out
    assert "blocked by guard: confirm first with ask_user (delete table:orders)" in out
    assert "In your report, but they did not happen: delete data/customers.csv." in out
