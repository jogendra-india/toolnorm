"""Faults to inject into real tool results.

Each fault takes the original result text, the previous result of the same tool for a different
request, and a random generator. It returns the damaged text, or ``None`` if the fault cannot be
applied to this result. The faults are written from descriptions of how tools fail in practice,
not from ToolNorm's checks, and two of them ("swapped value", "small error") are here because
ToolNorm is expected to miss them.
"""

from __future__ import annotations

import ast
import contextlib
import copy
import json
import random
from collections.abc import Callable, Iterator
from typing import Any


def _parse(text: str) -> Any:
    if text.lstrip()[:1] in ("{", "["):
        for read in (json.loads, ast.literal_eval):  # some servers answer with Python literals
            with contextlib.suppress(ValueError, SyntaxError):
                return read(text)
    return None


def _write(data: Any, like: str) -> str:
    """The damaged data, in the notation of the original."""
    try:
        json.loads(like)
    except ValueError:
        return repr(data)
    return json.dumps(data)


def _slots(value: Any) -> Iterator[tuple[Any, Any]]:
    """Every (container, key) pair inside a JSON value."""
    items = value.items() if isinstance(value, dict) else enumerate(value)
    for key, item in items:
        yield value, key
        if isinstance(item, (dict, list)):
            yield from _slots(item)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _edit(
    text: str,
    rng: random.Random,
    wanted: Callable[[Any, Any], bool],
    change: Callable[[Any], Any],
) -> str | None:
    """Change one field, chosen at random. If it sits in a list of records, it changes in all
    of them, as it does when a mapping or a query breaks."""
    data = _parse(text)
    if not data:
        return None
    data = copy.deepcopy(data)
    slots = [(c, k) for c, k in _slots(data) if wanted(c, k)]
    if not slots:
        return None
    _, key = rng.choice(slots)
    hit = [(c, k) for c, k in slots if k == key] if isinstance(key, str) else [(_, key)]
    for container, name in hit:
        container[name] = change(container[name])
    return _write(data, text) if data != _parse(text) else None


def empty(text: str, other: str | None, rng: random.Random) -> str | None:
    data = _parse(text)
    return "[]" if isinstance(data, list) else "{}" if isinstance(data, dict) else ""


def empty_list(text: str, other: str | None, rng: random.Random) -> str | None:
    """Every non-empty list inside the result becomes empty."""
    data = _parse(text)
    if not isinstance(data, dict):
        return None
    slots = [(c, k) for c, k in _slots(data) if isinstance(c[k], list) and c[k]]
    for container, key in slots:
        container[key] = []
    return _write(data, text) if slots else None


def cut_raw(text: str, other: str | None, rng: random.Random) -> str | None:
    """The reply stops at a random point, as with a byte limit or a dropped connection."""
    return text[: int(len(text) * rng.uniform(0.2, 0.9))] if len(text) >= 40 else None


def fewer_items(text: str, other: str | None, rng: random.Random) -> str | None:
    """The longest list or table keeps only its first fifth; the JSON stays valid."""
    data = _parse(text)
    if not data:
        lines = text.splitlines(keepends=True)
        return "".join(lines[: len(lines) // 5]) if len(lines) >= 10 else None
    holders = [data] if isinstance(data, list) else []
    holders += [c[k] for c, k in _slots(data) if isinstance(c[k], (list, dict))]
    longest = max(holders, key=len, default=[])
    if len(longest) < 5:
        return None
    keep = max(1, len(longest) // 5)
    if isinstance(longest, list):
        del longest[keep:]
    else:
        for key in list(longest)[keep:]:
            del longest[key]
    return _write(data, text)


def frozen(text: str, other: str | None, rng: random.Random) -> str | None:
    """The tool answers with the result of an earlier, different request."""
    return other if other and other != text else None


def lost_field(text: str, other: str | None, rng: random.Random) -> str | None:
    data = _parse(text)
    if not data:
        return None
    keys = sorted({k for _, k in _slots(data) if isinstance(k, str)})
    if not keys:
        return None
    key = rng.choice(keys)
    for container, name in list(_slots(data)):
        if name == key and isinstance(container, dict):
            container.pop(name, None)
    return _write(data, text) if data else None


def null_field(text: str, other: str | None, rng: random.Random) -> str | None:
    return _edit(text, rng, lambda c, k: c[k] not in (None, "", [], {}), lambda _: None)


def wrong_type(text: str, other: str | None, rng: random.Random) -> str | None:
    return _edit(text, rng, lambda c, k: _is_number(c[k]), lambda _: "N/A")


def scaled(text: str, other: str | None, rng: random.Random) -> str | None:
    """A unit mix-up: a number is 100 times too large or too small."""
    factor = rng.choice([100, 0.01])
    return _edit(text, rng, lambda c, k: _is_number(c[k]) and c[k], lambda v: v * factor)


def zeroed(text: str, other: str | None, rng: random.Random) -> str | None:
    return _edit(text, rng, lambda c, k: _is_number(c[k]) and c[k], lambda _: 0)


def error_page(text: str, other: str | None, rng: random.Random) -> str | None:
    return (
        "<html><head><title>502 Bad Gateway</title></head>"
        "<body><h1>502 Bad Gateway</h1></body></html>"
    )


def soft_error(text: str, other: str | None, rng: random.Random) -> str | None:
    return json.dumps({"status": "degraded", "error": "upstream timeout", "data": None})


def swapped_value(text: str, other: str | None, rng: random.Random) -> str | None:
    """A field holds the value from another record: right shape, right range, wrong fact."""
    source = _parse(other or "")
    if not source:
        return None
    pool: dict[str, list[Any]] = {}
    for container, key in _slots(source):
        if isinstance(key, str) and isinstance(container[key], (str, int, float)):
            pool.setdefault(key, []).append(container[key])
    data = _parse(text)
    slots = [
        (c, k)
        for c, k in (_slots(data) if data else [])
        if isinstance(k, str) and any(v != c[k] for v in pool.get(k, []))
        and isinstance(c[k], (str, int, float))
    ]  # fmt: skip
    if not slots:
        return None
    container, key = rng.choice(slots)
    container[key] = rng.choice([v for v in pool[key] if v != container[key]])
    return _write(data, text)


def small_error(text: str, other: str | None, rng: random.Random) -> str | None:
    """A number is off by 10 to 30 percent."""
    factor = rng.choice([1, -1]) * rng.uniform(0.1, 0.3) + 1
    return _edit(text, rng, lambda c, k: _is_number(c[k]) and c[k], lambda v: v * factor)


FAULTS: dict[str, Callable[[str, str | None, random.Random], str | None]] = {
    "empty result": empty,
    "error page (HTML)": error_page,
    "error inside a success": soft_error,
    "cut off mid-way": cut_raw,
    "lists emptied": empty_list,
    "most items missing": fewer_items,
    "answer to another request": frozen,
    "field lost": lost_field,
    "field set to null": null_field,
    "number became text": wrong_type,
    "number became 0": zeroed,
    "number 100x off": scaled,
    "small error (10-30%)": small_error,
    "value from another record": swapped_value,
}
