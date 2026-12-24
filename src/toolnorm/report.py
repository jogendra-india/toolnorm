"""A single HTML file with what was learned and what was flagged. No scripts, no network."""

from __future__ import annotations

import html
import json
import time
from typing import Any

from .rules import Settings, fmt, show
from .store import Store

STYLE = """
:root{color-scheme:light dark;--line:#8884;--soft:#8881;--warn:#b45309}
@media(prefers-color-scheme:dark){:root{--warn:#fbbf24}}
body{font:15px/1.5 system-ui,sans-serif;max-width:960px;margin:2.5rem auto;padding:0 1rem}
h1{font-size:1.5rem;margin:0}h2{font-size:1.1rem;margin:2.5rem 0 .5rem}
p.sub{opacity:.7;margin:.2rem 0 0}
table{border-collapse:collapse;width:100%;font-size:.92rem}
th,td{text-align:left;padding:.4rem .7rem .4rem 0;border-bottom:1px solid var(--line)}
td{vertical-align:top}.n{font-variant-numeric:tabular-nums}
code{font:.88em ui-monospace,monospace;background:var(--soft);padding:.1em .3em;border-radius:4px}
.w{color:var(--warn);font-weight:600}
details{border-bottom:1px solid var(--line);padding:.5rem 0}summary{cursor:pointer}
.scroll{overflow-x:auto}
"""


def _when(at: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(at))


def describe(facts: dict[str, Any]) -> str:
    parts = [" or ".join(facts["types"]) or "null"]
    if "num" in facts:
        parts.append(f"{fmt(facts['num'][0])} to {fmt(facts['num'][1])}")
    if "len" in facts:
        parts.append(f"{fmt(facts['len'][0])} to {fmt(facts['len'][1])} items")
    return ", ".join(parts)


def presence(state: dict[str, Any], path: str) -> str:
    n, absent, _ = state["events"].get(f"missing:{path}", (0, 0, 0))
    if not n:
        return ""
    return "always there" if not absent else f"absent in {absent} of {n}"


def _table(head: list[str], rows: list[list[str]]) -> str:
    cells = "".join(f"<th>{h}</th>" for h in head)
    body = "".join("<tr>" + "".join(row) + "</tr>" for row in rows)
    return f'<div class="scroll"><table><tr>{cells}</tr>{body}</table></div>'


def render(store: Store) -> str:
    e = html.escape
    tools, warnings = store.tools(), store.warnings(100)
    rows, details = [], []
    for tool in tools:
        state = json.loads(tool["state"])
        name = f"{e(tool['server'])} / <b>{e(tool['tool'])}</b>"
        warned = f'<span class="w">{tool["warned"]}</span>' if tool["warned"] else "0"
        rows.append(
            [
                f"<td>{name}</td>",
                f'<td class="n">{tool["calls"]}</td>',
                f'<td class="n">{warned}</td>',
                f"<td>{_when(tool['last_seen'])}</td>",
            ]
        )
        fields = [
            [
                f"<td><code>{e(show(path).strip('`'))}</code></td>",
                f"<td>{e(describe(facts))}</td>",
                f"<td>{e(presence(state, path))}</td>",
            ]
            for path, facts in state["paths"].items()
        ]
        n, k, _ = state["events"].get("empty", (0, 0, 0))
        ready = not k and n >= Settings().needed("empty")
        note = (
            "never empty so far, so an empty result is flagged"
            if ready
            else f"empty in {k} of {n} results"
        )
        kinds = ", ".join(f"{kind} ({count})" for kind, count in state["kinds"].items())
        details.append(
            f"<details><summary>{name}</summary><p>Usually: {e(kinds) or 'nothing yet'}; {note}."
            f"</p>{_table(['Field', 'Normal values', 'Presence'], fields) if fields else ''}"
            "</details>"
        )
    flagged = [
        [
            f"<td>{_when(w['at'])}</td>",
            f"<td>{e(w['server'])} / <b>{e(w['tool'])}</b></td>",
            f"<td>{e(w['message'])}</td>",
        ]
        for w in warnings
    ]
    calls = sum(t["calls"] for t in tools)
    warned = sum(t["warned"] for t in tools)
    return (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>ToolNorm report</title><style>{STYLE}</style>"
        f'<h1>ToolNorm report</h1><p class="sub">{len(tools)} tools, {calls} results checked, '
        f"{warned} flagged. Written {_when(time.time())}.</p>"
        "<h2>Tools</h2>"
        + _table(["Tool", "Results", "Flagged", "Last call"], rows)
        + "<h2>Recent warnings</h2>"
        + (_table(["When", "Tool", "What was unusual"], flagged) if flagged else "<p>None.</p>")
        + "<h2>What is normal for each tool</h2>"
        + "".join(details)
        + "</html>\n"
    )
