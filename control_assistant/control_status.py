"""Deterministic mock control-status tool.

Three separate pieces, on purpose:

1. TOOL SPEC (prompts/tool_control_status.json) -- what the *model* sees. It is
   a request for well-formed arguments, not a guarantee.
2. validate_arguments() -- the authoritative check, in application code. Every
   argument the model proposes passes through here before anything runs.
3. execute() -- the deterministic implementation. Same input -> same output,
   no clock, no network, no randomness.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Any

TOOL_NAME = "get_control_status"
CONTROL_ID_RE = re.compile(r"^[A-Z][A-Z0-9]{1,3}-[0-9]{3}$")
ALLOWED_ARGS = frozenset({"control_id", "include_evidence"})
MAX_CONTROL_ID_LEN = 8


class ToolArgumentError(ValueError):
    """The model proposed arguments that application code refuses to run."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


class ControlNotFoundError(LookupError):
    pass


@dataclass(frozen=True)
class ControlStatusArgs:
    control_id: str
    include_evidence: bool = False


def load_tool_spec(path: Path) -> dict[str, Any]:
    spec = json.loads(path.read_text(encoding="utf-8"))
    if "toolSpec" not in spec or "name" not in spec["toolSpec"]:
        raise ValueError(f"{path} is not a Converse toolSpec")
    return spec


@lru_cache(maxsize=1)
def _catalog() -> dict[str, dict[str, Any]]:
    text = resources.files("control_assistant.data").joinpath("controls.json").read_text("utf-8")
    return json.loads(text)


def known_control_ids() -> list[str]:
    return sorted(_catalog())


def validate_arguments(raw: Any) -> ControlStatusArgs:
    """Validate model-proposed input. Never coerces: wrong types are rejected."""
    if not isinstance(raw, dict):
        raise ToolArgumentError([f"arguments must be a JSON object, got {type(raw).__name__}"])

    problems: list[str] = []
    unknown = sorted(set(raw) - ALLOWED_ARGS)
    if unknown:
        problems.append(f"unknown argument(s): {', '.join(unknown)}")

    control_id = raw.get("control_id")
    if control_id is None:
        problems.append("control_id is required")
    elif not isinstance(control_id, str):
        problems.append(f"control_id must be a string, got {type(control_id).__name__}")
    elif len(control_id) > MAX_CONTROL_ID_LEN or not CONTROL_ID_RE.fullmatch(control_id):
        problems.append(
            f"control_id {control_id[:40]!r} does not match the format AAA-123 "
            "(uppercase letter, 1-3 uppercase letters/digits, hyphen, 3 digits)"
        )

    include_evidence = raw.get("include_evidence", False)
    if not isinstance(include_evidence, bool):
        problems.append(f"include_evidence must be a boolean, got {type(include_evidence).__name__}")

    if problems:
        raise ToolArgumentError(problems)
    return ControlStatusArgs(control_id=control_id, include_evidence=include_evidence)


def execute(args: ControlStatusArgs, simulated_delay_seconds: float = 0.0) -> dict[str, Any]:
    """Run the lookup. Only ever called with validated arguments."""
    if simulated_delay_seconds > 0:  # used to demonstrate the tool timeout
        time.sleep(simulated_delay_seconds)
    record = _catalog().get(args.control_id)
    if record is None:
        raise ControlNotFoundError(args.control_id)
    result = {
        "control_id": args.control_id,
        "title": record["title"],
        "status": record["status"],
        "owner": record["owner"],
        "last_evaluated": record["last_evaluated"],
        "open_findings": record["open_findings"],
        "framework_refs": list(record["framework_refs"]),
    }
    if args.include_evidence:
        result["evidence"] = list(record["evidence"])
    return result
