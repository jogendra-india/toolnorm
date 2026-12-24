"""Turn a raw tool result into a small, comparable description.

Nothing in here learns or judges. ``observe`` answers "what does this result look like?":
its kind (object, text, empty, ...), which fields it has, and simple facts about each field.
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
import json
import math
import re
import secrets
from dataclasses import dataclass, field
from typing import Any

MAX_DEPTH = 6
MAX_PATHS = 200
MAX_ITEMS = 500  # items looked at per array
MAX_LABELS = 60  # most lines of a "label: value" text
MAX_LITERAL = 100_000  # longest text that is tried as a Python literal

_ERROR_TEXT = re.compile(r"\s*(error|exception|traceback|failed|failure|fatal)\b", re.I)
_EMPTY_TEXT = re.compile(
    r"\s*(\(?(no|0|zero)\b.{0,50}\b(found|results?|match(es)?|items?|rows?|records?|data)\b.{0,20}"
    r"|(null|none|undefined|nan|n/a|\[\]|\{\}|\(empty\)))\s*\.?\s*",
    re.I | re.S,
)
_HTML = re.compile(r"\s*(<!doctype html|<html[\s>]|<head[\s>]|<body[\s>])", re.I)
_CUT_MARK = re.compile(r"(\.\.\.|…|\[?\(?(output |result |content )?truncated\)?\]?\.*)\s*$", re.I)
_LABEL = re.compile(r"\s*(?:[-*] )?([A-Za-z][\w -]{0,40}):(?: (.*)|$)")
_PLACEHOLDERS = {"", "null", "none", "undefined", "nan", "n/a", "unknown", "tbd", "todo"}
# Object keys that are identifiers, not field names: "9690244451", "credit_card_4421", "a/b.txt".
_ID_KEY = re.compile(r"\d{3,}|[/#]|^[0-9a-f]{8,}$", re.I)
_PATH_SIGNS = str.maketrans(".[]", "___")  # these have a meaning inside a path


@dataclass
class FieldFacts:
    """What one result shows about one field path, over all places the path occurs."""

    count: int = 0
    types: set[str] = field(default_factory=set)
    blank: bool = False
    numbers: list[float] = field(default_factory=list)
    lengths: list[int] = field(default_factory=list)


@dataclass
class Observation:
    kind: str  # object, array, scalar, text, html, broken_json, empty, error, opaque
    digest: str = ""
    size: int = 0  # characters, for text results
    volume: int = 0  # non-blank leaf values (or characters, for text)
    abrupt: bool = False  # text that stops without a normal ending
    cut_mark: bool = False  # text that says it was truncated
    error_key: str = ""  # a field such as "error" that is set in a successful result
    fields: dict[str, FieldFacts] = field(default_factory=dict)
    objects: dict[str, int] = field(default_factory=dict)  # path -> number of objects there


def observe(value: Any, salt: bytes = b"") -> Observation:
    """Describe a tool result: a plain Python value, a JSON string, or text."""
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8", "replace")
    if isinstance(value, str):
        return _observe_text(value, salt)
    return _observe_json(value, salt)


def digest(value: Any, salt: bytes = b"") -> str:
    try:
        raw = json.dumps(value, sort_keys=True, default=str, ensure_ascii=False)
    except (RecursionError, TypeError, ValueError):  # too deep, mixed keys or circular
        raw = secrets.token_hex()  # equal to nothing
    return hashlib.blake2b(raw.encode("utf-8", "replace"), digest_size=12, key=salt).hexdigest()


def _observe_text(text: str, salt: bytes) -> Observation:
    stripped = text.strip()
    if not stripped:
        return Observation("empty")
    if stripped[0] in "{[":
        try:
            return _observe_json(json.loads(stripped), salt)
        except RecursionError:
            pass
        except ValueError as exc:
            # A failure at the very end means the document stops too early.
            if getattr(exc, "pos", 0) >= len(stripped) - 1 or "Unterminated string" in str(exc):
                return Observation("broken_json", digest(text, salt), len(text), len(text))
            parsed = _python_literal(stripped)
            if parsed is not None:
                return _observe_json(parsed, salt)
    if len(stripped) <= 120 and _EMPTY_TEXT.fullmatch(stripped):
        return Observation("empty")
    if _HTML.match(stripped):
        return Observation("html", digest(text, salt), len(text), len(text))
    if _ERROR_TEXT.match(stripped):
        return Observation("error", digest(text, salt), len(text), len(text))
    try:
        number = float(stripped)
    except ValueError:
        pass
    else:
        if math.isfinite(number):
            return _observe_json(number, salt)
    last = stripped[-1]
    fences = sum(1 for line in stripped.splitlines() if line.lstrip().startswith("```"))
    abrupt = (last.isalnum() or last in ",([{=-\\") and not text.endswith("\n")
    obs = Observation(
        "text",
        digest(text, salt),
        size=len(text),
        abrupt=abrupt or fences % 2 == 1,
        cut_mark=bool(_CUT_MARK.search(stripped[-80:])),
    )
    if labels := _labels(stripped):
        _walk(labels, "$", 0, obs)
    obs.volume = len(stripped)
    return obs


def _labels(text: str) -> dict[str, Any] | None:
    """Read text made of ``size: 5637`` lines as fields. The last line may be damaged."""
    lines = text.split("\n", MAX_LABELS)
    if not 3 <= len(lines) <= MAX_LABELS:
        return None
    found: dict[str, Any] = {}
    for i, line in enumerate(lines):
        match = _LABEL.match(line)
        if match is None or match[1] in found:
            if i == len(lines) - 1 and len(found) >= 2:
                break
            return None
        value: Any = (match[2] or "").strip()
        with contextlib.suppress(ValueError):
            value = float(value)
        found[match[1]] = value
    return found


def _python_literal(text: str) -> Any:
    """Some servers answer with ``str(rows)``: Python lists and dicts in place of JSON."""
    if len(text) > MAX_LITERAL or text[-1] not in "}]" or "'" not in text:
        return None
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        return None


def _observe_json(value: Any, salt: bytes) -> Observation:
    if value is None or (isinstance(value, (list, dict, str)) and not value):
        return Observation("empty")
    kind = {"object": "object", "array": "array"}.get(_type(value), "scalar")
    obs = Observation(kind, digest(value, salt))
    _walk(value, "$", 0, obs)
    if isinstance(value, dict):
        obs.error_key = _error_key(value)
        if obs.volume == 0:
            obs.kind = "empty"
    return obs


def _error_key(value: dict[str, Any]) -> str:
    for key, item in value.items():
        name = str(key).lower()
        if name in ("error", "errors", "error_message", "errormessage", "exception") and item:
            return str(key)
        if name in ("ok", "success") and item is False:
            return str(key)
    return ""


def _type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, (list, tuple)):
        return "array"
    return "other"


def _is_map(value: dict[str, Any]) -> bool:
    """True for objects used as a lookup table (keys are ids), not as a record."""
    if sum(1 for key in value if _ID_KEY.search(str(key))) * 2 >= len(value):
        return True
    children = list(value.values())
    if len(children) < 3 or not all(isinstance(c, dict) and c for c in children):
        return False
    first = set(children[0])
    return all(set(child) == first for child in children)


def _walk(value: Any, path: str, depth: int, obs: Observation) -> None:
    facts = obs.fields.get(path)
    if facts is None:
        if len(obs.fields) >= MAX_PATHS:
            return
        facts = obs.fields[path] = FieldFacts()
    kind = _type(value)
    facts.count += 1
    facts.types.add(kind)

    if kind == "object":
        if not value:
            facts.blank = True
            return
        if depth >= MAX_DEPTH:
            obs.volume += 1
            return
        if _is_map(value):
            facts.lengths.append(len(value))
            for item in list(value.values())[:MAX_ITEMS]:
                _walk(item, f"{path}.*", depth + 1, obs)
            return
        obs.objects[path] = obs.objects.get(path, 0) + 1
        for key, item in value.items():
            name = str(key).translate(_PATH_SIGNS)
            _walk(item, f"{path}.{name}", depth + 1, obs)
    elif kind == "array":
        facts.lengths.append(len(value))
        if not value:
            facts.blank = True
            return
        if depth >= MAX_DEPTH:
            obs.volume += 1
            return
        for item in value[:MAX_ITEMS]:
            _walk(item, f"{path}[]", depth + 1, obs)
    elif kind == "null":
        return
    elif kind == "string":
        if value.strip().lower() in _PLACEHOLDERS:
            facts.blank = True
        else:
            obs.volume += 1
    else:
        obs.volume += 1
        if kind == "number" and math.isfinite(float(value)):
            facts.numbers.append(float(value))
