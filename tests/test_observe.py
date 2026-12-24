import json

import pytest

from toolnorm.observe import digest, observe


@pytest.mark.parametrize(
    ("value", "kind"),
    [
        ({"a": 1}, "object"),
        ('{"a": 1}', "object"),
        ([1, 2], "array"),
        ("[{'id': 1, 'name': None}]", "array"),  # Python literals, as some servers send
        ("Sunny, 21 degrees.", "text"),
        ("42", "scalar"),
        ("", "empty"),
        ("  \n", "empty"),
        ("[]", "empty"),
        ("null", "empty"),
        (None, "empty"),
        ({"items": [], "next": None}, "empty"),
        ("No results found.", "empty"),
        ("No matches found", "empty"),
        ("<!DOCTYPE html><html><body>502</body></html>", "html"),
        ('{"items": [{"id": 1}, {"id"', "broken_json"),
        ('{"name": "unfinis', "broken_json"),
        ("Error: user not found", "error"),
        ("[INFO] started", "text"),
        ("{curly} braces in plain text", "text"),
    ],
)
def test_kind(value, kind):
    assert observe(value).kind == kind


def test_paths_and_objects():
    seen = observe({"items": [{"id": 1, "tags": ["x"]}, {"id": 2, "tags": []}]})
    assert set(seen.fields) == {
        "$",
        "$.items",
        "$.items[]",
        "$.items[].id",
        "$.items[].tags",
        "$.items[].tags[]",
    }
    assert seen.objects["$.items[]"] == 2
    assert seen.fields["$.items[].tags"].blank


def test_lookup_tables_are_not_records():
    seen = observe({"variants": {"9690244451": {"price": 1}, "1111222233": {"price": 2}}})
    assert "$.variants.*.price" in seen.fields
    assert not any("9690244451" in path for path in seen.fields)


def test_labelled_text_has_fields():
    seen = observe("size: 5637\ncreated: Thu Dec 24\npermissions: 644\nisFile: true")
    assert seen.kind == "text"
    assert seen.fields["$.size"].numbers == [5637.0]
    assert observe("Dear all:\nthis is a letter\nwith lines").fields == {}


def test_huge_and_deep_values_stay_bounded():
    deep = value = {}
    for _ in range(5000):
        value["x"] = value = {}
    assert len(observe(deep).fields) < 20
    assert observe("[" * 100_000).kind in {"text", "broken_json"}
    wide = observe({f"k{chr(97 + i % 26)}{chr(97 + i // 26)}": i for i in range(600)})
    assert len(wide.fields) <= 200


def test_digest_ignores_key_order_and_depends_on_salt():
    assert digest({"a": 1, "b": 2}) == digest({"b": 2, "a": 1})
    assert digest("x", b"one") != digest("x", b"two")
    same = json.dumps({"a": [1, 2]})
    assert observe(same).digest == observe({"a": [1, 2]}).digest


def test_values_that_are_not_json_do_not_crash():
    loop = []
    loop.append(loop)
    for value in (loop, {1: "a", "b": 2}, {"when": object()}, float("nan"), {1, 2}, b"\xff"):
        observe(value)
        digest(value)
