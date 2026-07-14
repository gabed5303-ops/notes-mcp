"""Server entry point.

Wires the data layer to a FastMCP server and runs it over stdio — the
transport Claude Desktop and Claude Code use to talk to local MCP servers.

IMPORTANT: a stdio MCP server communicates JSON-RPC over stdout. Never
print() from this process; use stderr (or the logging module, which
FastMCP configures to stderr) for diagnostics.
"""

from __future__ import annotations

import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from .db import NotesDB
from .tools import register_tools

DB_ENV_VAR = "NOTES_MCP_DB"
DEFAULT_DB_PATH = Path.home() / ".notes-mcp" / "notes.db"

INSTRUCTIONS = """\
Personal notes server. Use it to store and retrieve the user's notes:
- add_note / update_note / delete_note to manage content
- get_note to read one note in full (by ID or exact title)
- search_notes (keyword and/or tag) and list_recent_notes to discover notes
Note IDs are stable integers; prefer them over titles once known.
"""


def resolve_db_path() -> Path:
    """Database location: $NOTES_MCP_DB if set, else ~/.notes-mcp/notes.db.

    An absolute default matters here: MCP hosts launch servers with an
    arbitrary working directory, so a relative path would scatter databases
    across launch locations.
    """
    env = os.environ.get(DB_ENV_VAR)
    return Path(env).expanduser() if env else DEFAULT_DB_PATH


def create_server(db_path: str | Path | None = None) -> FastMCP:
    """Build the FastMCP server with all tools registered.

    Factory function (rather than module-level singleton) so tests can spin
    up isolated servers against temp databases.
    """
    db = NotesDB(db_path if db_path is not None else resolve_db_path())
    mcp = FastMCP("notes", instructions=INSTRUCTIONS)
    register_tools(mcp, db)
    return mcp


def main() -> None:
    """Console-script entry point (`notes-mcp`)."""
    create_server().run(transport="stdio")


if __name__ == "__main__":
    main()
