"""Command line: ``toolnorm wrap -- <server command>`` and tools to look at what was learned."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

from . import __version__
from .guard import ToolNorm
from .report import describe, render
from .rules import Settings, show
from .store import Store


def server_name(command: list[str]) -> str:
    """A readable default name: the first argument that looks like a package or a script."""
    launchers = {"npx", "uvx", "uv", "node", "python", "python3", "docker", "run", "bunx"}
    for part in command:
        base = part.rstrip("/").split("/")[-1]
        if part.startswith("-") or base in launchers or not base:
            continue
        return base.split("@")[0] or base
    return command[0]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="toolnorm",
        description="Warn an AI agent when a tool result does not look normal for that tool.",
    )
    parser.add_argument("--version", action="version", version=f"toolnorm {__version__}")
    db = argparse.ArgumentParser(add_help=False)
    db.add_argument("--db", metavar="PATH", help="database file (default: $TOOLNORM_DB, then "
                    "~/.local/share/toolnorm/toolnorm.db)")  # fmt: skip
    sub = parser.add_subparsers(dest="command", required=True)

    wrap = sub.add_parser("wrap", parents=[db], help="run an MCP server behind ToolNorm")
    wrap.add_argument("--name", help="name to store this server under")
    wrap.add_argument(
        "--sensitivity",
        choices=["low", "medium", "high"],
        default="medium",
        help="how soon to warn: high needs half as many earlier results, low twice as many",
    )
    wrap.add_argument(
        "--observe-only", action="store_true", help="learn and log, but never change a result"
    )
    wrap.add_argument(
        "--warning-first", action="store_true", help="put the warning before the result"
    )
    wrap.add_argument(
        "--keep-structured",
        action="store_true",
        help="leave structured results and output schemas alone, even though some clients "
        "then hide the warning from the model",
    )
    wrap.add_argument("server", nargs="+", metavar="-- command", help="the real server command")

    sub.add_parser("status", parents=[db], help="tools seen, calls and warnings")
    normal = sub.add_parser("show", parents=[db], help="what is normal for one tool")
    normal.add_argument("tool")
    history = sub.add_parser("history", parents=[db], help="recent warnings")
    history.add_argument("-n", type=int, default=20)
    report = sub.add_parser("report", parents=[db], help="write an HTML report")
    report.add_argument("-o", "--output", default="toolnorm-report.html")
    for name, text in (
        ("accept", "stop warning about the things a tool was flagged for so far"),
        ("forget", "delete everything learned about a tool"),
    ):
        cmd = sub.add_parser(name, parents=[db], help=text)
        cmd.add_argument("tool")
        cmd.add_argument("--server", help="needed if two servers have a tool with this name")
    demo = sub.add_parser("demo", help="see a tool go wrong, in ten seconds, with no setup")
    demo.add_argument("--fast", action="store_true", help="no pauses")
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        code = _main(argv)
        sys.stdout.flush()
        return code
    except BrokenPipeError:  # the reader left, as in `toolnorm history | head`
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


def _main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "wrap":
        return _wrap(args)
    if args.command == "demo":
        from .demo import play

        return play(pause=not args.fast)
    store = Store(args.db)
    try:
        return globals()[f"_{args.command}"](store, args)
    finally:
        store.close()


def _wrap(args: argparse.Namespace) -> int:
    from .proxy import Interceptor, log, run

    interceptor = None
    try:
        guard = ToolNorm(
            args.db,
            server=args.name or server_name(args.server),
            settings=Settings(sensitivity=args.sensitivity),
        )
        interceptor = Interceptor(
            guard,
            observe_only=args.observe_only,
            first=args.warning_first,
            keep_structured=args.keep_structured,
        )
    except (OSError, sqlite3.Error) as exc:
        log(f"cannot open the database ({exc}); running without checks")
    code = run(args.server, interceptor)
    sys.stdout.flush()
    os._exit(code)  # a thread may still be waiting for the client; do not wait with it


def _ago(at: float) -> str:
    seconds = max(0, time.time() - at)
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= size:
            return f"{int(seconds // size)}{unit} ago"
    return "just now"


def _status(store: Store, _: argparse.Namespace) -> int:
    rows = store.tools()
    if not rows:
        print(f"Nothing learned yet. Database: {store.path}")
        return 0
    print(f"{'server':<24} {'tool':<28} {'calls':>6} {'warned':>7}  last call")
    for row in rows:
        print(
            f"{row['server'][:24]:<24} {row['tool'][:28]:<28} {row['calls']:>6} "
            f"{row['warned']:>7}  {_ago(row['last_seen'])}"
        )
    return 0


def _history(store: Store, args: argparse.Namespace) -> int:
    for row in reversed(store.warnings(args.n)):
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(row["at"]))
        print(f"{when}  {row['server']}/{row['tool']}: {row['message']}")
    return 0


def _find(store: Store, tool: str, server: str | None = None) -> list:
    return [row for row in store.tools() if row["tool"] == tool and server in (None, row["server"])]


def _show(store: Store, args: argparse.Namespace) -> int:
    rows = _find(store, args.tool)
    if not rows:
        print(f"No results from a tool named {args.tool!r} yet.", file=sys.stderr)
        return 1
    settings = Settings()
    for row in rows:
        state = json.loads(row["state"])
        print(f"{row['server']}/{row['tool']}: {state['n']} normal results learned")
        print(f"  usually: {', '.join(f'{k} ({v})' for k, v in state['kinds'].items())}")
        for path, facts in state["paths"].items():
            print(f"  {show(path):<34} {describe(facts)}")
        never = sorted(
            key.split(":")[0]
            for key, (n, k, _) in state["events"].items()
            if ":" not in key and k == 0 and n >= settings.needed(key)
        )
        sometimes = [f"{key} ({k} of {n})" for key, (n, k, _) in state["events"].items() if k]
        print(f"  warns at once about: {', '.join(never) or 'nothing yet'}")
        if sometimes:
            print(f"  has happened before: {', '.join(sometimes[:12])}")
    return 0


def _report(store: Store, args: argparse.Namespace) -> int:
    Path(args.output).write_text(render(store), encoding="utf-8")
    print(f"Wrote {args.output}")
    return 0


def _one(store: Store, args: argparse.Namespace) -> str | None:
    rows = _find(store, args.tool, args.server)
    if len(rows) == 1:
        return rows[0]["server"]
    names = ", ".join(row["server"] for row in rows)
    print(
        f"More than one server has {args.tool!r}: {names}. Add --server."
        if rows
        else f"No tool named {args.tool!r}.",
        file=sys.stderr,
    )
    return None


def _accept(store: Store, args: argparse.Namespace) -> int:
    server = _one(store, args)
    if server is None:
        return 1
    guard = ToolNorm(store.path, server=server)
    accepted = guard.accept(args.tool)
    guard.close()
    if not accepted:
        print(f"Nothing new to accept for {server}/{args.tool}.")
    for code in accepted:
        print(f"{server}/{args.tool}: will not warn about {code!r} again")
    return 0


def _forget(store: Store, args: argparse.Namespace) -> int:
    server = _one(store, args)
    if server is None:
        return 1
    with store.transaction():
        store.forget(server, args.tool)
    print(f"Forgot {server}/{args.tool}.")
    return 0
