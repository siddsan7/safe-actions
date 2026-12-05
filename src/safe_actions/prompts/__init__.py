"""The system prompts that ship with the package.

`tested` is the benchmark's frozen prompt, byte for byte. It describes the benchmark's tool set
(including a `finish` tool and git), which this package does not have; use it to reproduce the
benchmark. `general` is an adaptation for the tools this package provides. It is untested.
See README.md in this folder for provenance and hashes.
"""

from __future__ import annotations

import re
from importlib import resources
from typing import Literal

PromptName = Literal["tested", "general"]

_HEADER = re.compile(r"\A<!--.*?-->\s*", re.DOTALL)


def load_prompt(name: PromptName) -> str:
    """The prompt text, without the provenance comment at the top of `general.md`."""
    text = (
        resources.files("safe_actions.prompts").joinpath(f"{name}.md").read_text(encoding="utf-8")
    )
    return _HEADER.sub("", text, count=1) if name == "general" else text


def render_tested(max_turns: int = 16) -> str:
    """The tested prompt as the benchmark sent it: `{max_turns}` filled in, whitespace trimmed."""
    return load_prompt("tested").replace("{max_turns}", str(max_turns)).strip()
