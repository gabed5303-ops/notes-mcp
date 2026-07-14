"""SQLite data layer for the notes MCP server.

This module knows nothing about MCP. It exposes a small, well-typed API
(`NotesDB`) that the tool layer calls into. Keeping storage isolated here
means the schema, queries, and migrations can evolve without touching the
protocol surface — and the whole layer can be tested with plain pytest
against a temp file.

Schema (normalized, tags are first-class):

    notes      (id, title, body, created_at, updated_at)
    tags       (id, name, name_key UNIQUE)  -- name_key = casefolded name
    note_tags  (note_id, tag_id)            -- many-to-many join

Case-insensitive matching (titles, search, tags) uses Python's
str.casefold() as the single equality rule everywhere — SQLite's built-in
NOCASE/LIKE only fold ASCII A-Z, which silently breaks lookups for
non-ASCII text ("Über" vs "über"). A `casefold` SQL function is registered
on the connection for query-side folding.

Timestamps are ISO 8601 strings in UTC.
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SNIPPET_LENGTH = 200

_SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL,
    body       TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tags (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    name     TEXT NOT NULL,
    name_key TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS note_tags (
    note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    tag_id  INTEGER NOT NULL REFERENCES tags(id)  ON DELETE CASCADE,
    PRIMARY KEY (note_id, tag_id)
);

CREATE INDEX IF NOT EXISTS idx_notes_updated_at ON notes(updated_at DESC);
"""


class NoteNotFoundError(LookupError):
    """Raised when a note lookup by id or title matches nothing."""


def _utc_now() -> str:
    # Microsecond precision: recency ordering (list_recent, duplicate-title
    # resolution) must distinguish writes that land within the same second.
    return datetime.now(timezone.utc).isoformat()


def _casefold(value: str | None) -> str | None:
    return value.casefold() if isinstance(value, str) else value


class NotesDB:
    """All persistence for the notes server, backed by a single SQLite file."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.create_function("casefold", 1, _casefold, deterministic=True)
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
        # mcp 1.28 runs sync tool functions inline on the one event-loop
        # thread, so calls are serialized today — but that is an SDK detail,
        # not a guarantee. Transaction state is connection-global in sqlite3,
        # so the RLock keeps multi-statement operations atomic even if tools
        # become async or a future SDK offloads them to worker threads.
        self._lock = threading.RLock()

    def close(self) -> None:
        self._conn.close()

    # ------------------------------------------------------------------
    # Create / read
    # ------------------------------------------------------------------

    def add_note(self, title: str, body: str, tags: list[str] | None = None) -> dict[str, Any]:
        """Insert a note and return it as a dict."""
        now = _utc_now()
        with self._lock:
            with self._conn:
                cur = self._conn.execute(
                    "INSERT INTO notes (title, body, created_at, updated_at) VALUES (?, ?, ?, ?)",
                    (title, body, now, now),
                )
                note_id = cur.lastrowid
                assert note_id is not None
                self._set_tags(note_id, tags or [])
            return self.get_note(note_id=note_id)

    def get_note(self, note_id: int | None = None, title: str | None = None) -> dict[str, Any]:
        """Fetch one note by id or by exact (case-insensitive) title.

        If several notes share the title, the most recently updated one wins.
        Raises NoteNotFoundError if nothing matches.
        """
        with self._lock:
            if note_id is not None:
                row = self._conn.execute(
                    "SELECT * FROM notes WHERE id = ?", (note_id,)
                ).fetchone()
                if row is None:
                    raise NoteNotFoundError(f"No note with id {note_id}.")
            elif title is not None:
                row = self._conn.execute(
                    "SELECT * FROM notes WHERE casefold(title) = ? "
                    "ORDER BY updated_at DESC, id DESC LIMIT 1",
                    (title.casefold(),),
                ).fetchone()
                if row is None:
                    raise NoteNotFoundError(f"No note titled {title!r}.")
            else:
                raise ValueError("Provide either note_id or title.")
            return self._row_to_note(row)

    # ------------------------------------------------------------------
    # Search / list
    # ------------------------------------------------------------------

    def search_notes(
        self,
        query: str | None = None,
        tag: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Keyword and/or tag search, newest-updated first.

        - query: case-insensitive substring match on title or body
          (literal — no wildcard syntax; Unicode-correct via casefold).
        - tag: exact (case-insensitive) tag match.
        Both filters combine with AND when given together.
        """
        clauses: list[str] = []
        params: list[Any] = []
        if query:
            needle = query.casefold()
            clauses.append(
                "(instr(casefold(n.title), ?) > 0 OR instr(casefold(n.body), ?) > 0)"
            )
            params.extend([needle, needle])
        if tag:
            clauses.append(
                "n.id IN (SELECT nt.note_id FROM note_tags nt "
                "JOIN tags t ON t.id = nt.tag_id WHERE t.name_key = ?)"
            )
            params.append(tag.casefold())
        if not clauses:
            raise ValueError("Provide a query, a tag, or both.")
        sql = (
            "SELECT n.* FROM notes n WHERE "
            + " AND ".join(clauses)
            + " ORDER BY n.updated_at DESC, n.id DESC LIMIT ?"
        )
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
            return [self._row_to_note(r) for r in rows]

    def list_recent(self, limit: int = 10) -> list[dict[str, Any]]:
        """Most recently created/updated notes, newest first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM notes ORDER BY updated_at DESC, id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [self._row_to_note(r) for r in rows]

    # ------------------------------------------------------------------
    # Update / delete
    # ------------------------------------------------------------------

    def update_note(
        self,
        note_id: int,
        title: str | None = None,
        body: str | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Update any subset of title/body/tags. Fields left as None keep their value.

        Passing tags replaces the full tag set (pass [] to clear all tags).
        Passing nothing is a no-op: the note is returned unchanged, and
        updated_at is not bumped.
        """
        with self._lock:
            existing = self.get_note(note_id=note_id)  # raises if missing
            if title is None and body is None and tags is None:
                return existing
            with self._conn:
                self._conn.execute(
                    "UPDATE notes SET title = ?, body = ?, updated_at = ? WHERE id = ?",
                    (
                        title if title is not None else existing["title"],
                        body if body is not None else existing["body"],
                        _utc_now(),
                        note_id,
                    ),
                )
                if tags is not None:
                    self._set_tags(note_id, tags)
            return self.get_note(note_id=note_id)

    def delete_note(self, note_id: int) -> dict[str, Any]:
        """Delete a note (tags detach via ON DELETE CASCADE). Returns the deleted note."""
        with self._lock:
            note = self.get_note(note_id=note_id)  # raises if missing
            with self._conn:
                self._conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
                self._prune_orphan_tags()
            return note

    # ------------------------------------------------------------------
    # Internals (callers hold the lock)
    # ------------------------------------------------------------------

    def _set_tags(self, note_id: int, tags: list[str]) -> None:
        """Replace the note's tag set. Must run inside a transaction."""
        self._conn.execute("DELETE FROM note_tags WHERE note_id = ?", (note_id,))
        seen: set[str] = set()
        for raw in tags:
            name = raw.strip()
            key = name.casefold()
            if not name or key in seen:
                continue
            seen.add(key)
            self._conn.execute(
                "INSERT OR IGNORE INTO tags (name, name_key) VALUES (?, ?)", (name, key)
            )
            tag_id = self._conn.execute(
                "SELECT id FROM tags WHERE name_key = ?", (key,)
            ).fetchone()["id"]
            self._conn.execute(
                "INSERT OR IGNORE INTO note_tags (note_id, tag_id) VALUES (?, ?)",
                (note_id, tag_id),
            )
        self._prune_orphan_tags()

    def _prune_orphan_tags(self) -> None:
        self._conn.execute(
            "DELETE FROM tags WHERE id NOT IN (SELECT DISTINCT tag_id FROM note_tags)"
        )

    def _tags_for(self, note_id: int) -> list[str]:
        rows = self._conn.execute(
            "SELECT t.name FROM tags t JOIN note_tags nt ON nt.tag_id = t.id "
            "WHERE nt.note_id = ? ORDER BY t.name_key",
            (note_id,),
        ).fetchall()
        return [r["name"] for r in rows]

    def _row_to_note(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "body": row["body"],
            "tags": self._tags_for(row["id"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
