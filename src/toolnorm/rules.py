"""The judgement: which facts about a result are unusual *for this tool*.

Every check is the same question asked about a different event ("the field is missing", "the
result is empty", "the number is far outside its past range"):

    How often has this event happened in this tool's earlier results?

A warning is given when the event has **never** happened in at least ``N`` earlier results, or
has happened in fewer than ``rare`` (1 in 100) of them. ``N`` depends on the kind of event, see
``FAMILIES``. So a search tool that often finds nothing is never warned about for being empty,
and an optional field stops causing warnings after it has been absent once or twice.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from .observe import FieldFacts, Observation

# family -> (N: clean results needed before a first warning, may a long streak become normal?)
FAMILIES: dict[str, tuple[int, bool]] = {
    "error_field": (0, False),
    "cut_json": (0, False),
    "html": (0, False),
    "empty": (15, False),
    "kind": (10, True),
    "shrunk": (0, False),
    "repeat": (15, False),
    "stale": (10, False),
    "missing": (10, True),
    "type": (10, True),
    "null": (15, True),
    "blank": (15, True),
    "sign": (20, True),
    "range": (30, True),
    "count": (30, True),
    "short": (30, True),
    "cut_text": (30, True),
}
# Most telling first; decides which findings a short warning mentions.
PRIORITY = list(FAMILIES)


@dataclass(frozen=True)
class Settings:
    """``sensitivity`` scales how much history a check needs: low 2x, medium 1x, high 0.5x."""

    sensitivity: str = "medium"
    rare: float = 0.01
    adapt_after: int = 50  # same change on this many results in a row becomes the new normal

    def needed(self, family: str) -> int:
        scale = {"low": 2.0, "medium": 1.0, "high": 0.5}[self.sensitivity]
        return math.ceil(FAMILIES[family][0] * scale)


@dataclass(frozen=True)
class Finding:
    family: str
    path: str
    message: str

    @property
    def code(self) -> str:
        return f"{self.family}:{self.path}" if self.path else self.family


@dataclass
class Event:
    """One yes/no question about a result, with the words to use if the answer is unusual."""

    family: str
    path: str
    happened: bool
    message: str = ""

    @property
    def key(self) -> str:
        return f"{self.family}:{self.path}" if self.path else self.family


def show(path: str) -> str:
    """A field path that is safe to put in front of a model: no free text from the tool."""
    clean = re.sub(r"[^\w.\[\]*$-]", "_", path)
    clean = clean[2:] if clean.startswith("$.") else clean
    clean = "the result" if clean == "$" else f"`{clean}`"
    return clean if len(clean) <= 62 else clean[:58] + "…`"


def fmt(number: float) -> str:
    if number == int(number) and abs(number) < 1e15:
        return str(int(number))
    return f"{number:.4g}"


# --- learned ranges -------------------------------------------------------------------------


def outside(value: float, low: float, high: float) -> bool:
    """Far outside [low, high]: more than ten times beyond either end. Ranges that touch zero
    have no such ratio; there it means further away than the whole width of the range."""
    if low <= value <= high:
        return False
    if low > 0 and value > 0:
        return value < low / 10 or value > high * 10
    width = max(high - low, abs(high), abs(low), 1e-9)
    return not (low - width <= value <= high + width)


def median(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[len(ordered) // 2]


# --- events ---------------------------------------------------------------------------------


def whole_events(obs: Observation, state: dict[str, Any]) -> Iterator[Event]:
    """Events about the result as a whole."""
    n = state["n"]
    yield Event("empty", "", obs.kind == "empty", f"it is empty, unlike the {n} earlier results")
    if obs.kind == "empty":
        return
    yield Event("html", "", obs.kind == "html", "it is an HTML page, not the usual data")
    yield Event("cut_json", "", obs.kind == "broken_json", "it is JSON that stops before its end")
    if obs.kind in ("html", "broken_json"):
        return
    kinds = state["kinds"]
    if kinds:
        usual = max(kinds, key=kinds.get)
        yield Event(
            "kind", "", obs.kind not in kinds, f"it is {_a(obs.kind)}, but usually {_a(usual)}"
        )
    yield Event(
        "error_field",
        "",
        bool(obs.error_key),
        f"it says the call succeeded, but {show(obs.error_key)} reports a problem",
    )
    if obs.kind == "text":
        seen = state["sizes"]
        if seen:
            low, high = seen
            yield Event(
                "short",
                "",
                obs.size < low and outside(obs.size, low, high),
                f"it is only {obs.size} characters long; the shortest before was {fmt(low)}",
            )
        yield Event(
            "cut_text", "", obs.abrupt or obs.cut_mark, "its text seems to stop in the middle"
        )


def _a(kind: str) -> str:
    return {"object": "a JSON object", "array": "a JSON list", "scalar": "a single value"}.get(
        kind, "plain text"
    )


def field_events(obs: Observation, state: dict[str, Any]) -> Iterator[Event]:
    """Events about the fields inside a JSON result."""
    known = state["paths"]
    for path, facts in known.items():
        parent, seen = _parent(path), obs.fields.get(path)
        if parent in obs.objects:
            present = seen.count if seen else 0
            yield Event(
                "missing",
                path,
                present < obs.objects[parent],
                f"the field {show(path)} is missing",
            )
        if seen is not None:
            yield from _value_events(path, facts, seen)


def _value_events(path: str, facts: dict[str, Any], seen: FieldFacts) -> Iterator[Event]:
    name = show(path)
    yield Event("null", path, "null" in seen.types, f"{name} is null")
    types = seen.types - {"null"}
    if types and facts["types"]:
        new = sorted(types - set(facts["types"]))
        yield Event(
            "type",
            path,
            bool(new),
            f"{name} is a {'/'.join(new)}, but was always a {'/'.join(facts['types'])}",
        )
    if types & {"string", "array", "object"}:
        yield Event("blank", path, seen.blank, f"{name} is empty")
    if seen.numbers and "num" in facts:
        low, high = facts["num"]
        value = median(seen.numbers)
        shown = ("around " if len(set(seen.numbers)) > 1 else "") + fmt(value)
        if low > 0:
            yield Event("sign", path, value <= 0, f"{name} is {shown}, but was always above zero")
        yield Event(
            "range",
            path,
            outside(value, low, high) and not (low > 0 >= value),
            f"{name} is {shown}; earlier values were {fmt(low)} to {fmt(high)}",
        )
    if seen.lengths and "len" in facts:
        low, high = facts["len"]
        length = median([float(x) for x in seen.lengths])
        yield Event(
            "count",
            path,
            0 < length < low and outside(length, low, high),
            f"{name} has only {fmt(length)} items; the fewest before was {fmt(low)}",
        )


def _parent(path: str) -> str:
    if path.endswith("[]"):
        return ""  # array items are never "missing"; an empty array is a "blank" event
    head, _, tail = path.rpartition(".")
    return "" if tail == "*" else head


# --- learning -------------------------------------------------------------------------------


def new_state() -> dict[str, Any]:
    return {
        "n": 0,
        "kinds": {},
        "sizes": None,
        "paths": {},
        "objects": {},
        "events": {},
        "accepted": [],
        "change_gap": None,
    }


def is_unusual(state: dict[str, Any], event: Event, settings: Settings) -> bool:
    if event.key in state["accepted"]:
        return False
    n, k, streak = state["events"].get(event.key, (0, 0, 0))
    if streak and k:  # still the same episode: judge it as we judged its first result
        n, k = n - 1, k - 1
    if k == 0:
        return n >= settings.needed(event.family)
    return k / (n + 1) < settings.rare


def count_event(state: dict[str, Any], event: Event, settings: Settings) -> None:
    """Record one answer. A run of consecutive occurrences is one episode, so an outage that
    lasts for 40 calls does not teach ToolNorm that outages are normal. For the families that
    may change for good, a very long run is accepted as the new normal."""
    n, k, streak = state["events"].get(event.key, (0, 0, 0))
    if event.happened:
        streak += 1
        if streak == 1:
            n, k = n + 1, k + 1
        elif streak == settings.adapt_after and FAMILIES[event.family][1]:
            k = max(k, math.ceil((n + 3) * settings.rare)) + 1
            n += 1
    else:
        n, streak = n + 1, 0
    state["events"][event.key] = [n, k, streak]


def learn_values(state: dict[str, Any], obs: Observation) -> None:
    """Fold a result that raised no warning into the picture of what is normal."""
    state["kinds"][obs.kind] = state["kinds"].get(obs.kind, 0) + 1
    if obs.kind == "text":
        state["sizes"] = _widen(state["sizes"], obs.size)
    paths, events = state["paths"], state["events"]
    for path, seen in obs.fields.items():
        facts = paths.get(path)
        if facts is None:
            if len(paths) >= 400:
                continue
            facts = paths[path] = {"types": []}
            earlier = state["objects"].get(_parent(path), 0)
            if earlier:  # the parent was there before without this field, so it is optional
                events[f"missing:{path}"] = [earlier, earlier, 0]
        facts["types"] = sorted(set(facts["types"]) | (seen.types - {"null"}))
        if seen.numbers:
            facts["num"] = _widen(facts.get("num"), median(seen.numbers))
        if seen.lengths and max(seen.lengths) > 0:
            facts["len"] = _widen(facts.get("len"), median([float(x) for x in seen.lengths]))
    for path in obs.objects:
        state["objects"][path] = state["objects"].get(path, 0) + 1


def _widen(span: list[float] | None, value: float) -> list[float]:
    if span is None:
        return [value, value]
    return [min(span[0], value), max(span[1], value)]
