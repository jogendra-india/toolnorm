"""Record tool calls from real, unmodified MCP servers.

    python bench/collect_mcp.py --repo PATH/some-git-clone --out calls.jsonl

Starts the reference filesystem, git, memory, sqlite and time servers (through ``npx`` and
``uvx``, at pinned versions) and sends them a scripted, seeded mix of read and write requests
about one git repository. The results are real; the requests come from this script, not from a
model. The filesystem server works on a temporary copy of the repository.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import shutil
import sqlite3
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

from toolnorm.proxy import payload

SERVERS = {
    "filesystem": ["npx", "-y", "@modelcontextprotocol/server-filesystem@2.5.0"],
    "git": ["uvx", "mcp-server-git==2026.12.18"],
    "memory": ["npx", "-y", "@modelcontextprotocol/server-memory@2.2.4"],
    "sqlite": ["uvx", "--with", "mcp<2", "mcp-server-sqlite==2025.4.25"],
    "time": ["uvx", "mcp-server-time==2026.12.18"],
}
ZONES = ["UTC", "Asia/Tokyo", "Europe/Paris", "America/New_York", "Asia/Kolkata", "Africa/Cairo"]
WORDS = ["test", "error", "return", "import", "class", "header", "config", "docs", "zebra", "qux"]


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True)
    return done.stdout.decode("utf-8", "replace")


class Workload:
    """Produces plausible requests about one repository."""

    def __init__(self, repo: Path, copy: Path, database: Path, rng: random.Random):
        self.repo, self.copy, self.database, self.rng = repo, copy, database, rng
        names = git(repo, "ls-files").splitlines()
        self.files = [n for n in names if (copy / n).is_file() and (copy / n).stat().st_size]
        self.text = [n for n in self.files if n.endswith((".py", ".md", ".rst", ".toml", ".cfg"))]
        self.folders = sorted({str(Path(n).parent) for n in self.files})
        log = git(repo, "log", "-400", "--no-merges", "--format=%H%x09%an%x09%at%x09%s")
        self.commits = [line.split("\t", 3) for line in log.splitlines()]
        self.people = sorted({c[1] for c in self.commits})
        self.notes = 0
        self._fill_database()

    def _fill_database(self) -> None:
        db = sqlite3.connect(self.database)
        db.execute("CREATE TABLE commits (sha TEXT, author TEXT, at INTEGER, subject TEXT)")
        db.executemany("INSERT INTO commits VALUES (?, ?, ?, ?)", self.commits)
        db.execute("CREATE TABLE files (path TEXT, bytes INTEGER, lines INTEGER)")
        for name in self.files:
            data = (self.copy / name).read_bytes()
            row = (name, len(data), data.count(b"\n"))
            db.execute("INSERT INTO files VALUES (?, ?, ?)", row)
        db.commit()
        db.close()

    def request(self, server: str) -> tuple[str, dict[str, Any]]:
        return getattr(self, f"_{server}")()

    def _filesystem(self) -> tuple[str, dict[str, Any]]:
        pick = self.rng.choice
        folder, file, text = pick(self.folders), pick(self.files), pick(self.text)
        self.notes += 1
        return self.rng.choices(
            [
                ("read_text_file", {"path": str(self.copy / text)}),
                ("read_text_file", {"path": str(self.copy / text), "head": pick([20, 50])}),
                ("list_directory", {"path": str(self.copy / folder)}),
                ("list_directory_with_sizes", {"path": str(self.copy / folder)}),
                ("directory_tree", {"path": str(self.copy / folder)}),
                ("get_file_info", {"path": str(self.copy / file)}),
                (
                    "search_files",
                    {"path": str(self.copy), "pattern": f"**/*{pick(WORDS)}*"},
                ),
                (
                    "write_file",
                    {
                        "path": str(self.copy / f"note{self.notes}.md"),
                        "content": f"# {pick(self.commits)[3]}\n",
                    },
                ),
            ],
            weights=[6, 2, 4, 2, 1, 4, 3, 1],
        )[0]

    def _git(self) -> tuple[str, dict[str, Any]]:
        pick = self.rng.choice
        repo = {"repo_path": str(self.repo)}
        sha = pick(self.commits)[0]
        return self.rng.choices(
            [
                ("git_log", {**repo, "max_count": pick([1, 3, 5, 10])}),
                ("git_show", {**repo, "revision": sha}),
                ("git_diff", {**repo, "target": sha}),
                ("git_status", repo),
                ("git_branch", {**repo, "branch_type": pick(["local", "remote", "all"])}),
            ],
            weights=[2, 6, 3, 1, 1],
        )[0]

    def _memory(self) -> tuple[str, dict[str, Any]]:
        pick = self.rng.choice
        person, other, commit = pick(self.people), pick(self.people), pick(self.commits)
        entity = {"name": person, "entityType": "person", "observations": [commit[3]]}
        relation = {"from": person, "to": other, "relationType": "worked_with"}
        return self.rng.choices(
            [
                ("create_entities", {"entities": [entity]}),
                ("create_relations", {"relations": [relation]}),
                (
                    "add_observations",
                    {"observations": [{"entityName": person, "contents": [commit[3]]}]},
                ),
                ("search_nodes", {"query": pick(WORDS)}),
                ("open_nodes", {"names": [person, other]}),
                ("read_graph", {}),
            ],
            weights=[4, 2, 2, 3, 3, 1],
        )[0]

    def _sqlite(self) -> tuple[str, dict[str, Any]]:
        pick = self.rng.choice
        author = pick(self.people).replace("'", "''")
        query = pick(
            [
                f"SELECT sha, subject FROM commits WHERE author = '{author}' LIMIT 20",
                f"SELECT * FROM commits WHERE subject LIKE '%{pick(WORDS)}%' LIMIT 10",
                "SELECT author, COUNT(*) AS n FROM commits GROUP BY author ORDER BY n DESC "
                f"LIMIT {pick([3, 5, 10])}",
                f"SELECT path, bytes FROM files WHERE bytes > {pick([1000, 10000, 10**7])}",
                f"SELECT SUM(lines) AS total FROM files WHERE path LIKE '%{pick(WORDS)}%'",
            ]
        )
        return self.rng.choices(
            [
                ("read_query", {"query": query}),
                ("list_tables", {}),
                ("describe_table", {"table_name": pick(["commits", "files"])}),
            ],
            weights=[8, 1, 2],
        )[0]

    def _time(self) -> tuple[str, dict[str, Any]]:
        a, b = self.rng.sample(ZONES, 2)
        clock = f"{self.rng.randrange(24):02}:{self.rng.randrange(60):02}"
        return self.rng.choice(
            [
                ("get_current_time", {"timezone": a}),
                (
                    "convert_time",
                    {"source_timezone": a, "time": clock, "target_timezone": b},
                ),
            ]
        )


async def record(name: str, extra: list[str], work: Workload, count: int) -> list[dict]:
    command = [*SERVERS[name], *extra]
    env = {**os.environ, "MEMORY_FILE_PATH": str(work.copy.parent / "memory.jsonl")}
    rows = []
    async with Client(
        stdio_client(StdioServerParameters(command=command[0], args=command[1:], env=env))
    ) as client:
        for _ in range(count):
            tool, args = work.request(name)
            result = await client.call_tool(tool, args)
            if result.is_error:
                continue  # these say so themselves; ToolNorm does not judge them
            data = payload(result.model_dump(mode="json", by_alias=True, exclude_none=True))
            if data is not ...:
                text = data if isinstance(data, str) else json.dumps(data)
                rows.append({"tool": f"{name}/{tool}", "args": args, "text": text})
    return rows


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--count", type=int, default=600, help="calls per server")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    rng = random.Random(args.seed)
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder).resolve()
        copy, database = base / "repo", base / "data.db"
        shutil.copytree(args.repo, copy, ignore=shutil.ignore_patterns(".git"))
        work = Workload(args.repo.resolve(), copy, database, rng)
        extra = {"filesystem": [str(base)], "sqlite": ["--db-path", str(database)]}
        streams = []
        for name in SERVERS:
            count = args.count if name != "time" else args.count // 4
            streams.append(await record(name, extra.get(name, []), work, count))
            print(f"{name}: {len(streams[-1])} results", flush=True)
    # Interleave the servers, keeping each server's own order.
    order = [i for i, stream in enumerate(streams) for _ in stream]
    rng.shuffle(order)
    iterators = [iter(stream) for stream in streams]
    with args.out.open("w") as out:
        for i in order:
            out.write(json.dumps(next(iterators[i])) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
