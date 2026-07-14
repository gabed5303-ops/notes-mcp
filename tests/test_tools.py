"""Integration tests: drive the server through a real MCP client session.

Uses the SDK's in-memory transport (`create_connected_server_and_client_session`),
so every call goes through the full MCP stack — initialization handshake,
tool discovery, JSON Schema validation, structured output — exactly as a
host like Claude Desktop would exercise it, minus the process boundary.

The session helper is entered inside each test body rather than in a pytest
fixture: the SDK helper uses anyio cancel scopes, which must be entered and
exited in the same task, and pytest-asyncio runs fixture setup/teardown in
different tasks.
"""

from contextlib import asynccontextmanager

from mcp.shared.memory import create_connected_server_and_client_session
from notes_mcp.server import create_server

EXPECTED_TOOLS = {
    "add_note",
    "get_note",
    "search_notes",
    "update_note",
    "delete_note",
    "list_recent_notes",
}


@asynccontextmanager
async def notes_session(tmp_path):
    server = create_server(db_path=tmp_path / "notes.db")
    async with create_connected_server_and_client_session(server) as client:
        yield client


async def test_all_tools_listed_with_schemas(tmp_path):
    async with notes_session(tmp_path) as session:
        result = await session.list_tools()
        tools = {t.name: t for t in result.tools}
        assert set(tools) == EXPECTED_TOOLS
        for tool in tools.values():
            assert tool.description, f"{tool.name} is missing a description"
            assert tool.inputSchema.get("type") == "object"
            assert tool.outputSchema is not None, f"{tool.name} has no output schema"


async def test_add_then_get_roundtrip(tmp_path):
    async with notes_session(tmp_path) as session:
        added = await session.call_tool(
            "add_note",
            {"title": "MCP research", "body": "Model Context Protocol notes", "tags": ["ai"]},
        )
        assert not added.isError
        note = added.structuredContent
        assert note["id"] == 1
        assert note["tags"] == ["ai"]

        by_id = await session.call_tool("get_note", {"note_id": 1})
        assert by_id.structuredContent["title"] == "MCP research"

        by_title = await session.call_tool("get_note", {"title": "mcp research"})
        assert by_title.structuredContent["id"] == 1


async def test_get_note_id_wins_over_title(tmp_path):
    async with notes_session(tmp_path) as session:
        first = await session.call_tool("add_note", {"title": "First", "body": "a"})
        await session.call_tool("add_note", {"title": "Second", "body": "b"})

        # Docstring contract: when both are given, note_id wins.
        both = await session.call_tool(
            "get_note", {"note_id": first.structuredContent["id"], "title": "Second"}
        )
        assert both.structuredContent["title"] == "First"


async def test_update_note_with_no_fields_is_noop(tmp_path):
    async with notes_session(tmp_path) as session:
        added = await session.call_tool("add_note", {"title": "Same", "body": "unchanged"})
        note = added.structuredContent

        result = await session.call_tool("update_note", {"note_id": note["id"]})
        assert not result.isError
        assert result.structuredContent == note  # updated_at not bumped


async def test_get_note_error_paths(tmp_path):
    async with notes_session(tmp_path) as session:
        missing = await session.call_tool("get_note", {"note_id": 12345})
        assert missing.isError
        assert "12345" in missing.content[0].text

        no_args = await session.call_tool("get_note", {})
        assert no_args.isError


async def test_search_by_keyword_and_tag(tmp_path):
    async with notes_session(tmp_path) as session:
        await session.call_tool(
            "add_note", {"title": "Physics", "body": "quantum entanglement", "tags": ["science"]}
        )
        await session.call_tool(
            "add_note", {"title": "Dinner", "body": "pasta recipe", "tags": ["cooking"]}
        )

        by_query = await session.call_tool("search_notes", {"query": "quantum"})
        assert by_query.structuredContent["count"] == 1
        assert by_query.structuredContent["notes"][0]["title"] == "Physics"

        by_tag = await session.call_tool("search_notes", {"tag": "cooking"})
        assert by_tag.structuredContent["notes"][0]["title"] == "Dinner"

        no_criteria = await session.call_tool("search_notes", {})
        assert no_criteria.isError


async def test_update_note_partial_and_tags(tmp_path):
    async with notes_session(tmp_path) as session:
        added = await session.call_tool(
            "add_note", {"title": "Draft", "body": "v1", "tags": ["wip"]}
        )
        note_id = added.structuredContent["id"]

        updated = await session.call_tool(
            "update_note", {"note_id": note_id, "body": "v2", "tags": ["done"]}
        )
        out = updated.structuredContent
        assert out["title"] == "Draft"
        assert out["body"] == "v2"
        assert out["tags"] == ["done"]

        missing = await session.call_tool("update_note", {"note_id": 999, "body": "x"})
        assert missing.isError


async def test_delete_note(tmp_path):
    async with notes_session(tmp_path) as session:
        added = await session.call_tool("add_note", {"title": "Ephemeral", "body": "bye"})
        note_id = added.structuredContent["id"]

        deleted = await session.call_tool("delete_note", {"note_id": note_id})
        assert deleted.structuredContent == {
            "id": note_id,
            "title": "Ephemeral",
            "deleted": True,
        }

        gone = await session.call_tool("get_note", {"note_id": note_id})
        assert gone.isError

        again = await session.call_tool("delete_note", {"note_id": note_id})
        assert again.isError


async def test_list_recent_notes(tmp_path):
    async with notes_session(tmp_path) as session:
        for i in range(3):
            await session.call_tool("add_note", {"title": f"Note {i}", "body": "b"})

        recent = await session.call_tool("list_recent_notes", {"limit": 2})
        out = recent.structuredContent
        assert out["count"] == 2
        assert [n["title"] for n in out["notes"]] == ["Note 2", "Note 1"]


async def test_snippet_truncation_boundaries(tmp_path):
    from notes_mcp.db import SNIPPET_LENGTH

    async with notes_session(tmp_path) as session:
        # exactly at the limit: returned whole, no ellipsis
        await session.call_tool("add_note", {"title": "AtLimit", "body": "x" * SNIPPET_LENGTH})
        # one over the limit: truncated with ellipsis
        await session.call_tool(
            "add_note", {"title": "OverLimit", "body": "y" * (SNIPPET_LENGTH + 1)}
        )

        at = await session.call_tool("search_notes", {"query": "AtLimit"})
        snippet = at.structuredContent["notes"][0]["snippet"]
        assert snippet == "x" * SNIPPET_LENGTH and not snippet.endswith("…")

        over = await session.call_tool("search_notes", {"query": "OverLimit"})
        snippet = over.structuredContent["notes"][0]["snippet"]
        assert len(snippet) == SNIPPET_LENGTH + 1
        assert snippet == "y" * SNIPPET_LENGTH + "…"


async def test_input_schema_rejects_bad_arguments(tmp_path):
    async with notes_session(tmp_path) as session:
        # limit above the declared maximum (le=100) must be rejected by validation
        bad = await session.call_tool("list_recent_notes", {"limit": 1000})
        assert bad.isError
