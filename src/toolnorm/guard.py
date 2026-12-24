"""The public Python API: ``ToolNorm.check`` judges one result and learns from it."""

from __future__ import annotations

import functools
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import rules
from .observe import Observation, digest, observe
from .rules import Event, Finding, Settings
from .store import Store


@dataclass(frozen=True)
class Verdict:
    """``warning`` is the text to show the agent, or an empty string if the result is normal."""

    tool: str
    findings: tuple[Finding, ...] = ()
    earlier: int = 0  # results this tool had given before

    @property
    def ok(self) -> bool:
        return not self.findings

    @property
    def warning(self) -> str:
        if not self.findings:
            return ""
        what = "; ".join(f.message for f in self.findings[:2])
        more = len(self.findings) - 2
        if more > 0:
            what += f"; and {more} more unusual thing{'s' if more > 1 else ''}"
        basis = f" (compared with {self.earlier} earlier results)" if self.earlier > 1 else ""
        return (
            f"[ToolNorm] Warning: this result looks unusual for this tool{basis}: {what}. "
            "It may be wrong or incomplete. Retry once or check it another way before you rely "
            "on it, and if you cannot confirm it, say so in your answer."
        )


class ToolNorm:
    """Learns what each tool normally returns.

    >>> guard = ToolNorm(":memory:")
    >>> guard.check("search", {"q": "tea"}, {"hits": [1, 2]}).ok
    True
    """

    def __init__(
        self,
        db: str | Path | None = None,
        *,
        server: str = "local",
        settings: Settings | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.store = Store(db)
        self.server = server
        self.settings = settings or Settings()
        self._clock = clock
        self._lock = threading.Lock()

    def close(self) -> None:
        self.store.close()

    def check(self, tool: str, args: Any, result: Any, *, learn: bool = True) -> Verdict:
        """Judge ``result`` against what ``tool`` returned before, then learn from it.

        ``learn=False`` only judges: nothing is stored."""
        salt = self.store.salt
        obs = observe(result, salt)
        if obs.kind == "error":
            return Verdict(tool)  # it already says so itself, and is not a normal result
        key, now = digest(args, salt), self._clock()
        with self._lock, self.store.transaction():
            state = self.store.load(self.server, tool) or rules.new_state()
            events = [*rules.whole_events(obs, state), *self._request_events(tool, key, obs, state)]
            if obs.kind in state["kinds"]:
                events += rules.field_events(obs, state)
            unusual = [
                e for e in events if e.happened and rules.is_unusual(state, e, self.settings)
            ]
            verdict = Verdict(tool, _findings(unusual), state["n"])
            if not learn:
                return verdict
            self._learn(tool, key, obs, state, events, bool(unusual), now)
            self.store.save(self.server, tool, state, bool(unusual), now)
            if unusual:
                codes = [f.code for f in verdict.findings]
                text = "; ".join(f.message for f in verdict.findings)
                self.store.log_warning(self.server, tool, codes, text, now)
        return verdict

    def guard(self, function: Callable[..., Any]) -> Callable[..., tuple[Any, str]]:
        """Decorator: the wrapped function returns ``(result, warning)``."""

        @functools.wraps(function)
        def wrapper(*args: Any, **kwargs: Any) -> tuple[Any, str]:
            result = function(*args, **kwargs)
            call = {"args": args, "kwargs": kwargs}
            return result, self.check(function.__name__, call, result).warning

        return wrapper

    def accept(self, tool: str, server: str | None = None) -> list[str]:
        """Never again warn about the things this tool was flagged for so far. Returns them."""
        server = server or self.server
        with self._lock, self.store.transaction():
            state = self.store.load(server, tool)
            if state is None:
                raise KeyError(tool)
            new = sorted(self.store.flagged(server, tool) - set(state["accepted"]))
            state["accepted"] += new
            self.store.replace_state(server, tool, state)
        return new

    # --- internals --------------------------------------------------------------------------

    def _request_events(
        self, tool: str, key: str, obs: Observation, state: dict[str, Any]
    ) -> list[Event]:
        """Events that compare this result with those of earlier requests."""
        events = []
        before = self.store.request(self.server, tool, key)
        if before is not None and before["volume"] > 0:
            if before["seen"] >= 2:
                now = 0 if obs.kind == "empty" else obs.volume
                events.append(
                    Event(
                        "shrunk",
                        "",
                        now < before["volume"] * 0.5,
                        "the same request returned "
                        + ("data" if not now else "over twice as much data")
                        + " before",
                    )
                )
            gap = self._clock() - before["at"]
            if state["change_gap"] is not None and gap >= state["change_gap"]:
                events.append(
                    Event(
                        "stale",
                        "",
                        before["digest"] == obs.digest,
                        "it is exactly the same as last time, but this tool's answer to a "
                        "repeated request normally changes",
                    )
                )
        if obs.kind != "empty" and not (before is not None and before["digest"] == obs.digest):
            others, same = self.store.other_requests(self.server, tool, key, obs.digest)
            if others:
                events.append(
                    Event(
                        "repeat",
                        "",
                        same > 0,
                        "it is exactly the same as the result of a different request",
                    )
                )
        return events

    def _learn(
        self,
        tool: str,
        key: str,
        obs: Observation,
        state: dict[str, Any],
        events: list[Event],
        flagged: bool,
        now: float,
    ) -> None:
        if flagged:
            # A suspicious result only counts as "this happened"; its values teach nothing.
            for event in events:
                if event.happened:
                    rules.count_event(state, event, self.settings)
            return
        before = self.store.request(self.server, tool, key)
        if before is not None and before["digest"] != obs.digest:
            gap = max(now - before["at"], 0.0)
            old = state["change_gap"]
            state["change_gap"] = gap if old is None else old * 0.8 + gap * 0.2
        for event in events:
            rules.count_event(state, event, self.settings)
        rules.learn_values(state, obs)
        state["n"] += 1
        volume = 0 if obs.kind == "empty" else obs.volume
        self.store.remember(self.server, tool, key, volume, obs.digest, now)


def _findings(events: list[Event]) -> tuple[Finding, ...]:
    ordered = sorted(events, key=lambda e: rules.PRIORITY.index(e.family))
    return tuple(Finding(e.family, e.path, e.message) for e in ordered)
