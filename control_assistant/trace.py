"""Run tracing: every Bedrock request/response and tool step as JSON lines.

Traces are what you show in a debrief ("walk through one API request"). They
are written under runs/ (git-ignored) and optionally echoed to stderr.
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO


class Tracer:
    def __init__(self, path: Path | None = None, echo: bool = False, stream: TextIO = sys.stderr):
        self.path = path
        self.echo = echo
        self.stream = stream
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)

    @classmethod
    def for_command(cls, command: str, echo: bool, runs_dir: Path = Path("runs")) -> "Tracer":
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        return cls(runs_dir / f"{stamp}-{command}.jsonl", echo=echo)

    def event(self, kind: str, **data: Any) -> None:
        record = {"ts": time.time(), "kind": kind, **data}
        line = json.dumps(record, default=str)
        if self.path:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        if self.echo:
            print(f"\n--- {kind} ---", file=self.stream)
            print(json.dumps(data, indent=2, default=str), file=self.stream)


NULL_TRACER = Tracer()
