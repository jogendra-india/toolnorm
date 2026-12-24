"""The detectors that are compared. Each has ``check(tool, args, text, learn)`` -> bool."""

from __future__ import annotations

import json
from typing import Any

from toolnorm import Settings, ToolNorm
from toolnorm.observe import observe


class Learned:
    name = "ToolNorm"

    def __init__(self, sensitivity: str = "medium"):
        self.now = 0.0
        self.guard = ToolNorm(
            ":memory:", settings=Settings(sensitivity=sensitivity), clock=lambda: self.now
        )
        self.last: tuple[str, ...] = ()

    def check(self, tool: str, args: Any, text: str, learn: bool = True) -> bool:
        verdict = self.guard.check(tool, args, text, learn=learn)
        self.last = tuple(f.code for f in verdict.findings)
        return not verdict.ok


class FixedRules:
    """What you can check without knowing the tool: empty, broken JSON, HTML, an error field."""

    name = "Fixed rules"

    def check(self, tool: str, args: Any, text: str, learn: bool = True) -> bool:
        seen = observe(text)
        return seen.kind in ("empty", "broken_json", "html") or bool(seen.error_key)


class FrozenSchema:
    """A schema inferred from a tool's first 10 results and then enforced: the same top-level
    type, every field that was always there, and the same field types."""

    name = "Schema from 10 results"

    def __init__(self, size: int = 10):
        self.size = size
        self.samples: dict[str, list[Any]] = {}

    def check(self, tool: str, args: Any, text: str, learn: bool = True) -> bool:
        seen = observe(text)
        if seen.kind == "error":
            return False
        samples = self.samples.setdefault(tool, [])
        if len(samples) < self.size:
            if learn:
                samples.append(seen)
            return False
        if seen.kind not in {s.kind for s in samples}:
            return True
        for path in set.intersection(*(set(s.fields) for s in samples)):
            if path not in seen.fields:
                return True
            types = set.union(*(s.fields[path].types for s in samples))
            if seen.fields[path].types - types:
                return True
        return False


def to_text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value)
