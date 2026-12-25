"""Training traces. Observe mode writes one JSON line per request, with hashed values only."""

from __future__ import annotations

import json
import time
from pathlib import Path

from .engine import READS, Call
from .names import snake


class Tracer:
    def __init__(self, path: str, digest) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._file = open(path, "a", encoding="utf-8", buffering=1 << 16)  # noqa: SIM115 - kept open
        self._hash = digest

    def write(self, call: Call, status: int, issued: list[tuple[str, str]]) -> None:
        listed = {id(ref) for ref, _ in call.listed}
        seen = {id(ref) for ref, _ in call.seen}
        unproven = {id(ref) for ref in call.unproven}
        row = {
            "t": round(time.time(), 3),
            "who": self._hash("who", call.caller.subject),
            "session": call.caller.session,
            "role": call.caller.role,
            "endpoint": call.endpoint.name,
            "write": call.endpoint.method not in READS,
            "status": status,
            "refs": [
                {
                    "spot": r.spot,
                    "type": r.type,
                    "id": self._hash("ref", f"{r.type}:{r.value}"),
                    "slip": next(
                        (n for n, g in (("none", unproven), ("listed", listed), ("seen", seen)) if id(r) in g), "own"
                    ),
                }
                for r in call.refs
            ],
            "reply": call.reading.verdict if call.reading else None,
            "issued": [self._hash("ref", f"{t}:{v}") for t, v in issued[:20]],
            "body": {
                snake(k): self._hash("once", str(v))
                for k, v in (call.body or {}).items()
                if isinstance(v, (str, int)) and not isinstance(v, bool)
            },
        }
        self._file.write(json.dumps(row) + "\n")

    def close(self) -> None:
        self._file.close()
