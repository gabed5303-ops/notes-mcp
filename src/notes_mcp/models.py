"""Pydantic models shared by the tool layer.

These models serve two purposes:

1. They are the return types of the MCP tools, so FastMCP derives each
   tool's ``outputSchema`` from them automatically — the client (Claude)
   sees exactly what shape of data every tool returns.
2. They validate data coming out of the database layer before it is
   serialized onto the wire.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class Note(BaseModel):
    """A complete note, including its full body."""

    id: int = Field(description="Unique numeric ID of the note.")
    title: str = Field(description="Title of the note.")
    body: str = Field(description="Full body text of the note.")
    tags: list[str] = Field(description="Tags attached to the note.")
    created_at: str = Field(description="Creation time (ISO 8601, UTC).")
    updated_at: str = Field(description="Last modification time (ISO 8601, UTC).")


class NoteSummary(BaseModel):
    """A lightweight view of a note used in list/search results."""

    id: int = Field(description="Unique numeric ID of the note.")
    title: str = Field(description="Title of the note.")
    snippet: str = Field(description="First ~200 characters of the body.")
    tags: list[str] = Field(description="Tags attached to the note.")
    updated_at: str = Field(description="Last modification time (ISO 8601, UTC).")


class SearchResult(BaseModel):
    """Result of a search_notes call."""

    query: str | None = Field(description="The keyword query that was searched, if any.")
    tag: str | None = Field(description="The tag that was filtered on, if any.")
    count: int = Field(description="Number of notes matched (up to the limit).")
    notes: list[NoteSummary] = Field(description="Matching notes, most recently updated first.")


class RecentNotes(BaseModel):
    """Result of a list_recent_notes call."""

    count: int = Field(description="Number of notes returned.")
    notes: list[NoteSummary] = Field(description="Notes ordered by last update, newest first.")


class DeleteResult(BaseModel):
    """Confirmation returned after deleting a note."""

    id: int = Field(description="ID of the deleted note.")
    title: str = Field(description="Title of the deleted note.")
    deleted: bool = Field(description="True if the note was removed.")
