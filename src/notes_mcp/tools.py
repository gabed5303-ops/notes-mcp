"""MCP tool definitions.

Each tool is a thin, well-documented wrapper around the data layer
(`NotesDB`). FastMCP generates the JSON Schema for every tool's inputs
from the type hints / ``Field`` descriptions, and for its outputs from
the Pydantic return models in ``models.py`` — so the docstrings and
annotations below are exactly what Claude sees when deciding how to
call each tool.

Errors are raised as plain exceptions (ValueError / NoteNotFoundError);
FastMCP converts them into MCP tool errors (``isError: true``) with the
message as content, which the client model can read and recover from.
"""

from __future__ import annotations

from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from .db import SNIPPET_LENGTH, NotesDB
from .models import DeleteResult, Note, NoteSummary, RecentNotes, SearchResult

# openWorldHint=False: these tools only touch the local database, never
# external systems. destructiveHint semantics per MCP spec: False asserts
# *only additive* updates — true for add_note, but update_note overwrites
# prior content irrecoverably, so it is annotated destructive like delete.
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
ADDITIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
DESTRUCTIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)


def _summary(note: dict) -> NoteSummary:
    body = note["body"]
    snippet = body[:SNIPPET_LENGTH] + ("…" if len(body) > SNIPPET_LENGTH else "")
    return NoteSummary(
        id=note["id"],
        title=note["title"],
        snippet=snippet,
        tags=note["tags"],
        updated_at=note["updated_at"],
    )


def register_tools(mcp: FastMCP, db: NotesDB) -> None:
    """Attach all note tools to the given FastMCP server."""

    @mcp.tool(annotations=ADDITIVE)
    def add_note(
        title: Annotated[str, Field(description="Title for the new note.", min_length=1)],
        body: Annotated[str, Field(description="Body text of the note (plain text or Markdown).")],
        tags: Annotated[
            list[str],
            Field(description="Optional tags to categorize the note, e.g. ['ideas', 'physics']."),
        ] = [],
    ) -> Note:
        """Create a new note with a title, body, and optional tags.

        Returns the stored note, including its assigned ID — reference that
        ID in later get/update/delete calls.
        """
        return Note(**db.add_note(title=title, body=body, tags=tags))

    @mcp.tool(annotations=READ_ONLY)
    def get_note(
        note_id: Annotated[
            int | None, Field(description="ID of the note to fetch. Preferred when known.")
        ] = None,
        title: Annotated[
            str | None,
            Field(
                description="Exact title of the note (case-insensitive). Used when note_id "
                "is not given; if several notes share the title, the most recently "
                "updated one is returned."
            ),
        ] = None,
    ) -> Note:
        """Retrieve a single note by its ID or exact title.

        Provide note_id OR title (note_id wins if both are given). Returns the
        full note including its body. Use search_notes for fuzzy matching.
        """
        if note_id is None and title is None:
            raise ValueError("Provide either note_id or title.")
        if note_id is not None:
            return Note(**db.get_note(note_id=note_id))
        return Note(**db.get_note(title=title))

    @mcp.tool(annotations=READ_ONLY)
    def search_notes(
        query: Annotated[
            str | None,
            Field(description="Keyword to match against note titles and bodies (case-insensitive substring)."),
        ] = None,
        tag: Annotated[
            str | None,
            Field(description="Return only notes carrying this exact tag (case-insensitive)."),
        ] = None,
        limit: Annotated[
            int, Field(description="Maximum number of results.", ge=1, le=100)
        ] = 10,
    ) -> SearchResult:
        """Search notes by keyword, by tag, or both (filters combine with AND).

        Results are summaries (ID, title, snippet, tags) ordered newest-updated
        first — fetch the full body of a hit with get_note.
        """
        if not query and not tag:
            raise ValueError("Provide a query, a tag, or both.")
        notes = db.search_notes(query=query, tag=tag, limit=limit)
        return SearchResult(
            query=query,
            tag=tag,
            count=len(notes),
            notes=[_summary(n) for n in notes],
        )

    @mcp.tool(annotations=DESTRUCTIVE)
    def update_note(
        note_id: Annotated[int, Field(description="ID of the note to update.")],
        title: Annotated[
            str | None, Field(description="New title. Omit to keep the current title.", min_length=1)
        ] = None,
        body: Annotated[
            str | None, Field(description="New body text. Omit to keep the current body.")
        ] = None,
        tags: Annotated[
            list[str] | None,
            Field(
                description="Replacement tag list. Omit to keep current tags; "
                "pass [] to remove all tags."
            ),
        ] = None,
    ) -> Note:
        """Edit an existing note's title, body, and/or tags.

        Only the fields you pass are changed. Passing tags replaces the whole
        tag set. Returns the updated note.
        """
        return Note(**db.update_note(note_id=note_id, title=title, body=body, tags=tags))

    @mcp.tool(annotations=DESTRUCTIVE)
    def delete_note(
        note_id: Annotated[int, Field(description="ID of the note to delete.")],
    ) -> DeleteResult:
        """Permanently delete a note by ID. This cannot be undone.

        Returns a confirmation with the deleted note's title.
        """
        note = db.delete_note(note_id=note_id)
        return DeleteResult(id=note["id"], title=note["title"], deleted=True)

    @mcp.tool(annotations=READ_ONLY)
    def list_recent_notes(
        limit: Annotated[
            int, Field(description="Maximum number of notes to return.", ge=1, le=100)
        ] = 10,
    ) -> RecentNotes:
        """List the most recently created or updated notes, newest first.

        Returns summaries — fetch a full note with get_note.
        """
        notes = db.list_recent(limit=limit)
        return RecentNotes(count=len(notes), notes=[_summary(n) for n in notes])
