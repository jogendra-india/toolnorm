"""SQLite storage. Holds statistics, field names and keyed hashes; never raw arguments or
results."""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tools (
    server TEXT NOT NULL, tool TEXT NOT NULL,
    calls INTEGER NOT NULL DEFAULT 0, warned INTEGER NOT NULL DEFAULT 0,
    first_seen REAL NOT NULL, last_seen REAL NOT NULL, state TEXT NOT NULL,
    PRIMARY KEY (server, tool));
CREATE TABLE IF NOT EXISTS requests (
    server TEXT NOT NULL, tool TEXT NOT NULL, args TEXT NOT NULL,
    seen INTEGER NOT NULL, volume INTEGER NOT NULL, digest TEXT NOT NULL, at REAL NOT NULL,
    PRIMARY KEY (server, tool, args));
CREATE INDEX IF NOT EXISTS requests_digest ON requests (server, tool, digest);
CREATE TABLE IF NOT EXISTS warnings (
    id INTEGER PRIMARY KEY, at REAL NOT NULL, server TEXT NOT NULL, tool TEXT NOT NULL,
    codes TEXT NOT NULL, message TEXT NOT NULL);
"""
MAX_REQUESTS = 500  # remembered requests per tool
MAX_WARNINGS = 5000


def default_path() -> Path:
    if override := os.environ.get("TOOLNORM_DB"):
        return Path(override).expanduser()
    base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(base) / "toolnorm" / "toolnorm.db"


class Store:
    def __init__(self, path: str | Path | None = None):
        self.path = str(path) if path is not None else str(default_path())
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(
            self.path, timeout=5, isolation_level=None, check_same_thread=False
        )
        self.db.row_factory = sqlite3.Row
        with contextlib.suppress(sqlite3.OperationalError):
            self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)
        self.db.execute("INSERT OR IGNORE INTO meta VALUES ('salt', ?)", (secrets.token_hex(16),))
        row = self.db.execute("SELECT value FROM meta WHERE key='salt'").fetchone()
        self.salt = bytes.fromhex(row["value"])

    def close(self) -> None:
        self.db.close()

    @contextlib.contextmanager
    def transaction(self) -> Iterator[None]:
        """Read-modify-write under one lock, so that two agents can share a database."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    # --- one tool ---------------------------------------------------------------------------

    def load(self, server: str, tool: str) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT state FROM tools WHERE server=? AND tool=?", (server, tool)
        ).fetchone()
        return json.loads(row["state"]) if row else None

    def save(self, server: str, tool: str, state: dict[str, Any], warned: bool, now: float) -> None:
        blob = json.dumps(state, separators=(",", ":"))
        self.db.execute(
            """INSERT INTO tools VALUES (?, ?, 1, ?, ?, ?, ?)
               ON CONFLICT (server, tool) DO UPDATE SET calls = calls + 1,
               warned = warned + excluded.warned, last_seen = excluded.last_seen,
               state = excluded.state""",
            (server, tool, int(warned), now, now, blob),
        )

    def replace_state(self, server: str, tool: str, state: dict[str, Any]) -> None:
        self.db.execute(
            "UPDATE tools SET state=? WHERE server=? AND tool=?",
            (json.dumps(state, separators=(",", ":")), server, tool),
        )

    def forget(self, server: str, tool: str) -> None:
        for table in ("tools", "requests", "warnings"):
            self.db.execute(f"DELETE FROM {table} WHERE server=? AND tool=?", (server, tool))

    # --- requests seen before ---------------------------------------------------------------

    def request(self, server: str, tool: str, args: str) -> sqlite3.Row | None:
        return self.db.execute(
            "SELECT * FROM requests WHERE server=? AND tool=? AND args=?", (server, tool, args)
        ).fetchone()

    def other_requests(self, server: str, tool: str, args: str, digest: str) -> tuple[int, int]:
        """(number of other requests known, how many of them had exactly this result)."""
        row = self.db.execute(
            """SELECT
                 (SELECT COUNT(*) FROM requests WHERE server=? AND tool=? AND args<>?) AS n,
                 (SELECT COUNT(*) FROM requests
                   WHERE server=? AND tool=? AND args<>? AND digest=?) AS same""",
            (server, tool, args, server, tool, args, digest),
        ).fetchone()
        return row["n"], row["same"]

    def remember(
        self, server: str, tool: str, args: str, volume: int, digest: str, now: float
    ) -> None:
        self.db.execute(
            """INSERT INTO requests VALUES (?, ?, ?, 1, ?, ?, ?)
               ON CONFLICT (server, tool, args) DO UPDATE SET seen = seen + 1,
               volume = excluded.volume, digest = excluded.digest, at = excluded.at""",
            (server, tool, args, volume, digest, now),
        )
        self.db.execute(
            """DELETE FROM requests WHERE server=? AND tool=? AND args IN (
                 SELECT args FROM requests WHERE server=? AND tool=?
                 ORDER BY at DESC LIMIT -1 OFFSET ?)""",
            (server, tool, server, tool, MAX_REQUESTS),
        )

    # --- history ----------------------------------------------------------------------------

    def log_warning(
        self, server: str, tool: str, codes: list[str], message: str, now: float
    ) -> None:
        cursor = self.db.execute(
            "INSERT INTO warnings (at, server, tool, codes, message) VALUES (?, ?, ?, ?, ?)",
            (now, server, tool, json.dumps(codes), message),
        )
        self.db.execute(
            "DELETE FROM warnings WHERE id <= ?", ((cursor.lastrowid or 0) - MAX_WARNINGS,)
        )

    def flagged(self, server: str, tool: str) -> set[str]:
        rows = self.db.execute(
            "SELECT codes FROM warnings WHERE server=? AND tool=?", (server, tool)
        ).fetchall()
        return {code for row in rows for code in json.loads(row["codes"])}

    def tools(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM tools ORDER BY server, tool").fetchall()

    def warnings(self, limit: int = 50) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM warnings ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
