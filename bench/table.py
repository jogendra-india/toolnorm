"""Print the README table from the saved numbers: python bench/table.py [bench/results.json]"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HELD_OUT = {"Airline support": "airline", "MCP servers": "requests"}


def rate(streams: list[dict], detector: str, fault: str | None) -> str:
    hits = tries = 0
    for stream in streams:
        cells = stream["detectors"][detector]["caught" if fault else "false"]
        for h, n in (cells[fault] if fault else cells).values():
            hits, tries = hits + h, tries + n
    return f"{100 * hits / tries:.1f}%"


def main() -> None:
    path = sys.argv[1] if len(sys.argv) > 1 else Path(__file__).with_name("results.json")
    data = json.loads(Path(path).read_text())
    sets = {name: [v for k, v in data.items() if word in k] for name, word in HELD_OUT.items()}
    both = [stream for streams in sets.values() for stream in streams]
    for name, streams in sets.items():
        print(f"{name}: {sum(s['calls'] for s in streams)} results")
    heads = [f"ToolNorm, {name}" for name in sets] + ["Fixed rules, both", "Schema, both"]
    print("\n| | " + " | ".join(heads) + " |\n|---|" + "---:|" * len(heads))
    for fault in [*both[0]["detectors"]["ToolNorm"]["caught"], None]:
        cells = [rate(streams, "ToolNorm", fault) for streams in sets.values()]
        cells += [rate(both, name, fault) for name in ("Fixed rules", "Schema from 10 results")]
        print(f"| {fault or '**False warnings on good results**'} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main()
