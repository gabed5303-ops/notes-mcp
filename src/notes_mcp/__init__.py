"""notes-mcp — a personal knowledge/notes MCP server backed by SQLite."""

from .db import NoteNotFoundError, NotesDB
from .server import create_server

__all__ = ["NotesDB", "NoteNotFoundError", "create_server"]
