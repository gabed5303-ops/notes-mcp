"""Live demo: spawn the notes-mcp server over stdio and exercise every tool.

This is exactly how Claude Desktop talks to the server — a subprocess with
JSON-RPC over stdin/stdout — just driven by a script instead of a model.

Run from anywhere:  uv run --directory <repo> python examples/demo.py
Uses a throwaway database; your real notes are untouched.
"""

import asyncio
import os
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

PROJECT_ROOT = Path(__file__).resolve().parents[1]


async def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        params = StdioServerParameters(
            command="uv",
            args=["run", "--directory", str(PROJECT_ROOT), "notes-mcp"],
            env={**os.environ, "NOTES_MCP_DB": f"{tmp}/demo.db"},
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                print(f"connected: {init.serverInfo.name} (protocol {init.protocolVersion})")

                tools = await session.list_tools()
                print(f"tools: {', '.join(sorted(t.name for t in tools.tools))}\n")

                async def call(tool: str, **args):
                    result = await session.call_tool(tool, args)
                    assert not result.isError, result.content
                    return result.structuredContent

                note = await call(
                    "add_note",
                    title="Reading list",
                    body="1. Gödel, Escher, Bach\n2. The Pragmatic Programmer",
                    tags=["books", "learning"],
                )
                print(f"add_note        → id={note['id']} tags={note['tags']}")

                note = await call("get_note", title="reading list")
                print(f"get_note        → {note['title']!r} ({len(note['body'])} chars)")

                note = await call("update_note", note_id=note["id"], tags=["books", "favorites"])
                print(f"update_note     → tags={note['tags']}")

                found = await call("search_notes", query="pragmatic")
                print(f"search_notes    → {found['count']} hit: {found['notes'][0]['title']!r}")

                recent = await call("list_recent_notes", limit=5)
                print(f"list_recent     → {recent['count']} note(s)")

                gone = await call("delete_note", note_id=note["id"])
                print(f"delete_note     → deleted {gone['title']!r}")

                print("\ndemo complete ✓")


if __name__ == "__main__":
    asyncio.run(main())
