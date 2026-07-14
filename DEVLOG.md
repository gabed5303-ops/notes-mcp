# DEVLOG — notes-mcp

Build log for a personal knowledge/notes MCP server. Each entry records what was built and, more importantly, *why it was built that way*.

---

## 2026-07-13 · Milestone 0 — Scope and goals

**Goal:** an MCP server that Claude Desktop and Claude Code can use out of the box to manage a personal note collection. Not a toy: real storage, real schemas, real tests.

**v1 scope:** six tools — `add_note`, `get_note`, `search_notes`, `update_note`, `delete_note`, `list_recent_notes` — over local SQLite.

**Explicit non-goals for v1:** multi-user support, sync, embeddings/semantic search, MCP resources & prompts. Kept in the roadmap so scope stays honest.

---

## 2026-07-13 · Milestone 1 — Scaffolding and SDK choice

**Decision: official `mcp` SDK (v1.28) with its FastMCP API**, not the standalone `fastmcp` 2.x fork.

- The requirement is "works with Claude Desktop and Claude Code out of the box, following official conventions" — the reference SDK is the safest way to guarantee that.
- FastMCP (bundled in the official SDK since 1.2) generates tool input schemas from Python type hints and output schemas from Pydantic return models. One source of truth; docs and validation can't drift apart.

**Decision: uv for project management.** Lockfile (`uv.lock`) makes the environment reproducible, and `uv run --directory … notes-mcp` gives hosts a single launch command that resolves the venv without any activation dance. Console script `notes-mcp` declared in `pyproject.toml`.

**Verified the SDK API surface before writing code** (signatures of `FastMCP.__init__`, `tool()`, `run()`) instead of trusting memory — the MCP SDK moves fast and blog posts about it age badly.

---

## 2026-07-13 · Milestone 2 — Data layer design

Wrote `db.py` first, deliberately MCP-free: a `NotesDB` class over `sqlite3`, testable with plain pytest. Layering rule: *the storage layer must not know the protocol exists.*

**Schema — normalized tags, not a JSON column:**

```
notes(id, title, body, created_at, updated_at)
tags(id, name UNIQUE COLLATE NOCASE)
note_tags(note_id → notes, tag_id → tags)   -- both ON DELETE CASCADE
```

Considered stuffing tags into a JSON/CSV column on `notes`. Rejected: tag search would become string matching, dedup would be manual, and cleanup impossible. The join table gives case-insensitive uniqueness (`COLLATE NOCASE`), AND-composable tag filters, and cascade deletion for free. Orphaned tags are pruned after tag-set changes and deletes.

**Search — `LIKE` substring matching for v1, not FTS5.** FTS5 is the obvious upgrade (ranking, prefix queries), but it brings query-syntax edge cases (a stray `"` or `-` in user input becomes a syntax error) and external-content-table triggers to keep in sync. v1 favors predictability; FTS5 is on the roadmap. One correctness detail that usually gets missed: user input is escaped with `ESCAPE '\'` so `%` and `_` in a query match literally.

**Timestamps: ISO 8601, UTC, stored as TEXT.** Sortable lexicographically, human-readable in any SQLite browser, no timezone ambiguity.

**Database location: absolute default (`~/.notes-mcp/notes.db`) + `NOTES_MCP_DB` override.** MCP hosts launch servers with an arbitrary cwd — a relative path would scatter one database per launch directory. This is a classic first-MCP-server trap.

---

## 2026-07-13 · Milestone 3 — Minimal working server (add_note + get_note)

Simplest end-to-end slice first: `server.py` (FastMCP instance + stdio entry point) and two tools. Once one tool round-trips through a real client, the rest is repetition, not risk.

- **Tools are registered in `register_tools(mcp, db)`** — a function taking the DB, not module-level globals, so tests can build isolated servers against temp databases.
- **stdio discipline:** stdout carries JSON-RPC; the server never prints. FastMCP's logging goes to stderr.
- **`get_note` accepts ID or exact title.** Titles aren't unique, so ambiguity resolves to the most recently updated match — documented in the tool description so the model knows the contract. IDs stay the preferred handle.

---

## 2026-07-13 · Milestone 4 — Full tool set

Added `search_notes`, `update_note`, `delete_note`, `list_recent_notes`.

- **Errors as tool errors, not crashes.** The data layer raises `NoteNotFoundError` / `ValueError` with actionable messages; FastMCP converts them to MCP tool errors (`isError: true`). The model can read "No note with id 42." and recover by searching first.
- **Partial updates:** `update_note` changes only the fields provided; `tags` replaces the whole set (`[]` clears). Simpler contract for a model to reason about than per-tag add/remove operations.
- **Search results are summaries** (ID, title, 200-char snippet, tags), not full bodies — keeps tool output small so the model's context isn't flooded; `get_note` fetches full bodies on demand.
- **Tool annotations:** `readOnlyHint` on get/search/list, `destructiveHint` on delete — hosts can gate destructive calls behind confirmation.
- **Input constraints in the schema** (`limit` 1–100, `title` min length 1) so bad calls are rejected by validation before touching the database.

---

## 2026-07-13 · Milestone 5 — Tests (and the two bugs they caught)

Two layers, mirroring the architecture:

1. **`test_db.py`** — 19 unit tests on the storage layer.
2. **`test_tools.py`** — 9 integration tests using the SDK's in-memory transport (`create_connected_server_and_client_session`): a genuine MCP client session doing the handshake, listing tools, calling them, and asserting on `structuredContent` and error flags.

Two real issues surfaced immediately — the reason the test milestone exists:

- **Second-precision timestamps broke recency ordering.** Notes created and updated within the same second tied on `updated_at`, and the ID tiebreaker returned the wrong note. Fix: full microsecond precision in `_utc_now()`.
- **anyio cancel-scope violation in the integration harness.** Holding the SDK's client-session context manager open across a pytest-asyncio *fixture* boundary fails (`Attempted to exit cancel scope in a different task`) because fixture setup and teardown run in different tasks. Fix: enter the context manager inside each test body via a small `asynccontextmanager` helper.

---

## 2026-07-13 · Milestone 6 — End-to-end verification

Final check outside the test suite: a script that spawns the real `notes-mcp` process (via `uv run`) and drives it over **stdio** with the SDK's `stdio_client` — the exact path Claude Desktop takes. Handshake (protocol `2025-11-25`), tool discovery, and all six tools verified against a temp database; server logs confirmed on stderr only.

Also ran a multi-agent adversarial code review over the finished project and folded the confirmed findings back in (see Milestone 7).

---

## 2026-07-14 · Milestone 7 — Adversarial review and fixes

Ran a 50-agent review harness over the finished project: four parallel reviewers (data-layer correctness, MCP-protocol conventions, test quality, docs accuracy), every raw finding then judged by two independent skeptics instructed to *refute* it — only findings both skeptics upheld survived. 13 confirmed, 10 rejected as noise. The confirmed ones were worth the exercise:

**Unicode case handling was genuinely broken (the best catch).** SQLite's `NOCASE` collation and `LIKE` fold ASCII A–Z only, but the tool descriptions promised "case-insensitive" unconditionally. Reproduced by the reviewers: a note titled "Über note" was unfindable via `get_note(title="über note")`, and tags "Ä"/"ä" were deduped by one rule (Python `str.lower()`) but looked up by a different one (`COLLATE NOCASE`) — so a tag could be stored yet unfindable by the exact string the caller supplied. Fix: one equality rule end-to-end — `str.casefold()`. Tags now store a display `name` plus a unique `name_key` (casefolded); title lookup and keyword search use a registered `casefold` SQL function with `instr()` substring matching, which also made `LIKE`-wildcard escaping unnecessary.

**`update_note` was mislabeled as non-destructive.** The MCP spec reserves `destructiveHint: false` for *purely additive* updates; overwriting a note's body destroys prior content irrecoverably. A host auto-approving "non-destructive" writes would silently allow a body wipe. Now annotated destructive, and all tools declare `openWorldHint: false` (closed-world local server).

**A load-bearing comment was factually wrong.** `db.py` justified `check_same_thread=False` by claiming FastMCP may run tools on worker threads — the installed SDK actually runs sync tools inline on the event-loop thread. Safety was real but incidental. The comment now states the true invariant, and a `threading.RLock` around public methods keeps multi-statement transactions atomic even if tools become async or a future SDK offloads them.

**Test gaps closed** (28 → 38 tests): the no-op-update contract, `note_id` winning over `title` in `get_note`, search-result ordering, snippet truncation at exactly-200/201 chars (the previous single 500-char test couldn't distinguish `>` from `>=`), `NOTES_MCP_DB` path resolution, and Unicode cases for titles, search, and tags.

**Docs corrected:** env-var snippet now shows its exact placement in `claude_desktop_config.json` plus the Claude Code `-e` form; README claims re-verified against the code.

Takeaway recorded for the portfolio narrative: the highest-value findings were where *two implicit rules disagreed* (Python vs SQLite case folding) and where *documentation asserted things the code didn't guarantee* — exactly the class of bug unit tests written by the same author tend to miss.

---

## 2026-07-14 · Milestone 8 — Publishing

Prepared the repo for public GitHub:

- **MIT license** — no-friction default for a portfolio project.
- **`examples/demo.py`** — a runnable script that spawns the real server as a subprocess and drives all six tools over stdio, exactly the path Claude Desktop takes. Every screenshot-style image in the README is rendered from this script's (and pytest's) actual output — nothing mocked.
- **Visual docs** (`docs/*.svg`) — demo session, architecture diagram, and test-suite summary, embedded in the README. SVG over PNG: crisp at any zoom, tiny, and diffable like code.
- **Commit history** — one commit per component (scaffold → data layer → server/tools/tests → demo → docs), mirroring the layering rather than pretending to replay the timeline; the DEVLOG is the timeline.
