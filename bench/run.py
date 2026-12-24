"""Measure ToolNorm on recorded tool traffic.

    python bench/run.py --tau PATH/tau-bench [--calls calls.jsonl] [--json results.json]

Two questions, answered separately:

1. False warnings. Every recorded result is replayed in its original order, undamaged, starting
   with an empty database. Each warning is counted as wrong.
2. Detection. At sampled points of the same replay, each fault is applied to the real result and
   the damaged version is judged without being learned. So every fault is judged with exactly the
   history the tool had at that moment, including almost none at the start.
"""

from __future__ import annotations

import argparse
import collections
import json
import random
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))

from detectors import FixedRules, FrozenSchema, Learned, to_text
from faults import FAULTS

from toolnorm.observe import observe

Call = tuple[str, Any, str]
SKIP = {"think"}  # a scratchpad that returns nothing by design
BUCKETS = ((0, 10), (10, 30), (30, 100), (100, 10**9))


def tau_calls(path: Path) -> list[Call]:
    """Tool calls that real models made in a published tau-bench run, in order."""
    calls: list[Call] = []
    for run in json.loads(path.read_text()):
        asked: dict[str, tuple[str, Any]] = {}
        for message in run["traj"]:
            for call in message.get("tool_calls") or []:
                function = call["function"]
                args = function["arguments"]
                args = json.loads(args) if isinstance(args, str) else args
                asked[call["id"]] = (function["name"], args)
            if message["role"] == "tool" and message.get("tool_call_id") in asked:
                name, args = asked[message["tool_call_id"]]
                if name not in SKIP:
                    calls.append((name, args, to_text(message["content"])))
    return calls


def recorded_calls(path: Path) -> list[Call]:
    with path.open() as lines:
        return [(c["tool"], c["args"], c["text"]) for c in map(json.loads, lines)]


def bucket(n: int) -> str:
    low, high = next(b for b in BUCKETS if b[0] <= n < b[1])
    return f"{low}+" if high == 10**9 else f"{low}-{high - 1}"


def measure(calls: list[Call], make: Any, sample: float, seed: int = 0) -> dict[str, Any]:
    detector, rng = make(), random.Random(seed)
    earlier: collections.Counter[str] = collections.Counter()
    last: dict[str, tuple[Any, str]] = {}
    false: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0])
    caught: dict[str, dict[str, list[int]]] = {
        name: collections.defaultdict(lambda: [0, 0]) for name in FAULTS
    }
    why: collections.Counter[str] = collections.Counter()
    for tool, args, text in calls:
        if hasattr(detector, "now"):
            detector.now += 60.0
        where = bucket(earlier[tool])
        usable = observe(text).kind not in ("empty", "error")
        if usable and rng.random() < sample:
            other = last.get(tool)
            stale = other[1] if other and other[0] != args else None
            for name, damage in FAULTS.items():
                bad = damage(text, stale, rng)
                if bad is None:
                    continue
                score = caught[name][where]
                score[1] += 1
                score[0] += detector.check(tool, args, bad, learn=False)
        warned = detector.check(tool, args, text)
        false[where][0] += warned
        false[where][1] += 1
        if warned:
            why.update(f"{tool} {code}" for code in getattr(detector, "last", ()))
        if usable:
            earlier[tool] += 1
            last[tool] = (args, text)
    return {"false": dict(false), "caught": {k: dict(v) for k, v in caught.items()}, "why": why}


def total(parts: dict[str, list[int]], buckets: list[str] | None = None) -> tuple[int, int]:
    rows = [v for k, v in parts.items() if buckets is None or k in buckets]
    return sum(r[0] for r in rows), sum(r[1] for r in rows)


def percent(hits: int, tries: int) -> str:
    return f"{100 * hits / tries:.1f}%" if tries else "-"


def latency(calls: list[Call]) -> dict[str, float]:
    detector, times = Learned(), []
    for tool, args, text in calls:
        start = time.perf_counter()
        detector.check(tool, args, text)
        times.append((time.perf_counter() - start) * 1000)
    times.sort()
    return {"median_ms": times[len(times) // 2], "p99_ms": times[int(len(times) * 0.99)]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--tau", type=Path, help="a clone of sierra-research/tau-bench")
    parser.add_argument("--calls", type=Path, help="a file written by collect_mcp.py")
    parser.add_argument("--only", help="run only streams whose name contains this")
    parser.add_argument("--sample", type=float, default=0.25)
    parser.add_argument("--json", type=Path, help="also write the numbers here")
    parser.add_argument("--why", action="store_true", help="list the causes of false warnings")
    args = parser.parse_args()

    streams: dict[str, list[Call]] = {}
    if args.tau:
        for file in sorted((args.tau / "historical_trajectories").glob("*.json")):
            streams[f"tau-bench {file.stem}"] = tau_calls(file)
    if args.calls:
        streams[f"MCP servers {args.calls.stem}"] = recorded_calls(args.calls)
    out: dict[str, Any] = {}
    for stream, calls in streams.items():
        if args.only and args.only not in stream:
            continue
        print(f"\n## {stream}: {len(calls)} calls, {len({c[0] for c in calls})} tools\n")
        makes = [Learned, FixedRules, FrozenSchema]
        results = {make.name: measure(calls, make, args.sample) for make in makes}
        names = list(results)
        print("| | " + " | ".join([*names, "ToolNorm, 30+ earlier results"]) + " |")
        print("|---|" + "---:|" * (len(names) + 1))
        mature = ["30-99", "100+"]
        for fault in FAULTS:
            cells = [percent(*total(results[n]["caught"][fault])) for n in names]
            cells.append(percent(*total(results["ToolNorm"]["caught"][fault], mature)))
            tries = total(results["ToolNorm"]["caught"][fault])[1]
            print(f"| {fault} (n={tries}) | " + " | ".join(cells) + " |")
        cells = [percent(*total(results[n]["false"])) for n in names]
        cells.append(percent(*total(results["ToolNorm"]["false"], mature)))
        print("| **warnings on good results** | " + " | ".join(cells) + " |")
        if args.why:
            for cause, n in results["ToolNorm"]["why"].most_common(40):
                print(f"    {n:4} {cause}")
        speed = latency(calls)
        print(f"\nTime per check: {speed['median_ms']:.2f} ms median, {speed['p99_ms']:.2f} ms p99")
        out[stream] = {
            "calls": len(calls),
            "latency": speed,
            "detectors": {
                n: {"false": r["false"], "caught": r["caught"]} for n, r in results.items()
            },
        }
    if args.json:
        args.json.write_text(json.dumps(out, indent=1) + "\n")


if __name__ == "__main__":
    main()
