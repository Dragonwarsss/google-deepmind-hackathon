"""The MCP server: tool surface, parity with REST, and the safe-open contract.

Parity matters because both interfaces are supposed to call the same application
use case. If they ever diverge, one of them is answering from its own logic.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from mcp.server.fastmcp import FastMCP

from local_knowledge.interfaces.http.app import API_PREFIX, create_app
from local_knowledge.interfaces.mcp.server import create_mcp_server
from tests.conftest import Harness

AUTH = {"Authorization": "Bearer test-token"}

EXPECTED_TOOLS = {
    "search_local_knowledge",
    "get_source_context",
    "list_recent_sources",
    "open_source",
}


def write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


@pytest.fixture
def server(harness: Harness) -> FastMCP:
    return create_mcp_server(harness.services)


@pytest.fixture
async def client(harness: Harness) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=create_app(harness.services))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1"
    ) as http_client:
        yield http_client


async def call_tool(server: FastMCP, name: str, **arguments: Any) -> Any:
    result = await server.call_tool(name, arguments)
    # FastMCP returns (content_blocks, structured_result); the structured payload
    # is what a client consumes.
    _, structured = result
    return structured


async def seed(harness: Harness, files: dict[str, str]) -> None:
    for name, content in files.items():
        write(harness.workspace / name, content)
    harness.approve(harness.workspace)
    await harness.drain()


class TestToolSurface:
    async def test_exactly_the_documented_tools_are_exposed(
        self, server: FastMCP
    ) -> None:
        tools = await server.list_tools()
        assert {tool.name for tool in tools} == EXPECTED_TOOLS

    async def test_every_tool_is_described(self, server: FastMCP) -> None:
        for tool in await server.list_tools():
            assert tool.description
            assert tool.inputSchema

    async def test_the_side_effecting_tool_says_so(self, server: FastMCP) -> None:
        tools = {tool.name: tool for tool in await server.list_tools()}
        assert "SIDE EFFECT" in (tools["open_source"].description or "")
        for read_only in EXPECTED_TOOLS - {"open_source"}:
            assert "Read-only" in (tools[read_only].description or "")

    async def test_open_source_accepts_only_an_identifier(
        self, server: FastMCP
    ) -> None:
        tools = {tool.name: tool for tool in await server.list_tools()}
        properties = tools["open_source"].inputSchema["properties"]
        # No path parameter exists, so a caller cannot ask for an arbitrary file.
        assert set(properties) == {"source_id"}

    async def test_the_search_limit_is_bounded_in_the_schema(
        self, server: FastMCP
    ) -> None:
        tools = {tool.name: tool for tool in await server.list_tools()}
        limit = tools["search_local_knowledge"].inputSchema["properties"]["limit"]
        assert limit["maximum"] == 50
        assert limit["minimum"] == 1

    async def test_the_instructions_mark_document_text_as_untrusted(
        self, server: FastMCP
    ) -> None:
        assert server.instructions is not None
        assert "untrusted data" in server.instructions


class TestSearchParity:
    async def test_rest_and_mcp_return_the_same_sources_in_the_same_order(
        self, server: FastMCP, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        await seed(
            harness,
            {
                "invoices.md": "Quarterly invoice reconciliation procedure.",
                "deploy.md": "Kubernetes deployment runbook and rollout steps.",
                "recipes.md": "How to braise short ribs slowly overnight.",
            },
        )
        query = {"query": "invoice reconciliation", "limit": 5}

        rest = (
            await client.post(f"{API_PREFIX}/search", json=query, headers=AUTH)
        ).json()["results"]
        mcp = await call_tool(server, "search_local_knowledge", **query)

        assert [item["source_id"] for item in mcp["result"]] == [
            item["source_id"] for item in rest
        ]

    async def test_both_interfaces_agree_on_the_full_result_shape(
        self, server: FastMCP, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        await seed(harness, {"notes.md": "Searchable body content here."})
        query = {"query": "searchable body"}

        rest = (
            await client.post(f"{API_PREFIX}/search", json=query, headers=AUTH)
        ).json()["results"]
        mcp = await call_tool(server, "search_local_knowledge", **query)
        assert mcp["result"] == rest

    async def test_both_interfaces_apply_the_same_filters(
        self, server: FastMCP, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        await seed(
            harness,
            {
                "notes.md": "Shared keyword markdown.",
                "notes.txt": "Shared keyword text.",
            },
        )
        query = {"query": "shared keyword", "extensions": [".txt"]}

        rest = (
            await client.post(f"{API_PREFIX}/search", json=query, headers=AUTH)
        ).json()["results"]
        mcp = await call_tool(server, "search_local_knowledge", **query)
        assert {item["extension"] for item in mcp["result"]} == {".txt"}
        assert mcp["result"] == rest

    async def test_both_interfaces_reject_an_unapproved_root(
        self, server: FastMCP, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        await seed(harness, {"notes.md": "Body content."})
        rest = await client.post(
            f"{API_PREFIX}/search",
            json={"query": "body", "root_ids": ["nope"]},
            headers=AUTH,
        )
        assert rest.status_code == 422

        with pytest.raises(Exception, match="not available"):
            await call_tool(
                server, "search_local_knowledge", query="body", root_ids=["nope"]
            )

    async def test_an_over_limit_request_is_rejected_by_the_schema(
        self, server: FastMCP
    ) -> None:
        with pytest.raises(Exception, match=r"less than or equal to 50"):
            await call_tool(server, "search_local_knowledge", query="x", limit=500)

    async def test_no_search_result_carries_an_embedding(
        self, server: FastMCP, harness: Harness
    ) -> None:
        await seed(harness, {"notes.md": "Body content here."})
        payload = await call_tool(server, "search_local_knowledge", query="body")
        assert "embedding" not in json.dumps(payload)


class TestSourceContext:
    async def test_context_returns_indexed_text_with_location_metadata(
        self, server: FastMCP, harness: Harness
    ) -> None:
        await seed(harness, {"notes.md": "# Heading\n\nBody content for context."})
        source_id = harness.state.list_sources()[0].source_id

        payload = await call_tool(server, "get_source_context", source_id=source_id)
        assert payload["source_id"] == source_id
        assert payload["chunks"]
        first = payload["chunks"][0]
        assert set(first) >= {
            "chunk_id",
            "ordinal",
            "text",
            "token_count",
            "heading",
            "page_start",
            "page_end",
            "slide_number",
        }

    async def test_context_never_returns_an_embedding(
        self, server: FastMCP, harness: Harness
    ) -> None:
        await seed(harness, {"notes.md": "Body content for context."})
        source_id = harness.state.list_sources()[0].source_id
        payload = await call_tool(server, "get_source_context", source_id=source_id)
        assert "embedding" not in json.dumps(payload)

    async def test_the_neighbor_count_is_bounded_by_the_schema(
        self, server: FastMCP, harness: Harness
    ) -> None:
        await seed(harness, {"notes.md": "Body content."})
        source_id = harness.state.list_sources()[0].source_id
        with pytest.raises(Exception, match="5"):
            await call_tool(
                server, "get_source_context", source_id=source_id, neighbors=99
            )

    async def test_an_unknown_source_is_reported(self, server: FastMCP) -> None:
        with pytest.raises(Exception, match="not in the index"):
            await call_tool(server, "get_source_context", source_id="nope")

    async def test_context_does_not_reread_the_original_file(
        self, server: FastMCP, harness: Harness
    ) -> None:
        path = write(harness.workspace / "notes.md", "Original body content.")
        harness.approve(harness.workspace)
        await harness.drain()
        source_id = harness.state.list_sources()[0].source_id

        # Delete the file: context comes from the index, so it still answers.
        path.unlink()
        payload = await call_tool(server, "get_source_context", source_id=source_id)
        assert "Original body content." in json.dumps(payload)


class TestRecentSources:
    async def test_recent_sources_are_listed(
        self, server: FastMCP, harness: Harness
    ) -> None:
        await seed(harness, {"a.md": "First content.", "b.md": "Second content."})
        payload = await call_tool(server, "list_recent_sources", limit=10)
        names = {item["display_name"] for item in payload["result"]}
        assert names == {"a.md", "b.md"}

    async def test_recent_sources_expose_no_trusted_state_path(
        self, server: FastMCP, harness: Harness
    ) -> None:
        await seed(harness, {"a.md": "Content."})
        payload = await call_tool(server, "list_recent_sources", limit=10)
        assert "canonical_path" not in json.dumps(payload)

    async def test_the_limit_is_bounded_by_the_schema(self, server: FastMCP) -> None:
        with pytest.raises(Exception, match="50"):
            await call_tool(server, "list_recent_sources", limit=999)

    async def test_extension_filtering_works(
        self, server: FastMCP, harness: Harness
    ) -> None:
        await seed(harness, {"a.md": "Markdown.", "b.txt": "Plain text."})
        payload = await call_tool(
            server, "list_recent_sources", limit=10, extensions=[".txt"]
        )
        assert [item["display_name"] for item in payload["result"]] == ["b.txt"]


class TestOpenSource:
    async def test_an_indexed_source_is_opened_after_validation(
        self, server: FastMCP, harness: Harness
    ) -> None:
        target = write(harness.workspace / "notes.md", "Body content.")
        harness.approve(harness.workspace)
        await harness.drain()
        source_id = harness.state.list_sources()[0].source_id

        payload = await call_tool(server, "open_source", source_id=source_id)
        assert payload["opened"] is True
        assert harness.opener.opened == [target.resolve()]

    async def test_an_unknown_identifier_opens_nothing(
        self, server: FastMCP, harness: Harness
    ) -> None:
        with pytest.raises(Exception, match="not in the index"):
            await call_tool(server, "open_source", source_id="nope")
        assert harness.opener.opened == []

    async def test_a_path_cannot_be_smuggled_in_place_of_an_identifier(
        self, server: FastMCP, harness: Harness
    ) -> None:
        write(harness.workspace / "notes.md", "Body content.")
        harness.approve(harness.workspace)
        await harness.drain()

        for attempt in [
            "/etc/passwd",
            "../../etc/passwd",
            "file:///etc/passwd",
            str(harness.workspace / "notes.md"),
        ]:
            with pytest.raises(Exception):  # noqa: B017
                await call_tool(server, "open_source", source_id=attempt)
        assert harness.opener.opened == []

    async def test_an_extra_path_argument_is_ignored_not_honored(
        self, server: FastMCP, harness: Harness, tmp_path: Path
    ) -> None:
        """A caller cannot widen the contract by passing an undeclared argument.

        The tool signature has no path parameter, so an extra one is dropped. What
        matters is that the resolved-from-state file is opened and the smuggled
        path never is.
        """
        target = write(harness.workspace / "notes.md", "Body content.")
        harness.approve(harness.workspace)
        await harness.drain()
        source_id = harness.state.list_sources()[0].source_id

        smuggled = tmp_path / "outside.md"
        smuggled.write_text("private", encoding="utf-8")
        await call_tool(server, "open_source", source_id=source_id, path=str(smuggled))
        assert harness.opener.opened == [target.resolve()]
        assert smuggled not in harness.opener.opened

    async def test_a_deleted_file_is_not_opened(
        self, server: FastMCP, harness: Harness
    ) -> None:
        path = write(harness.workspace / "notes.md", "Body content.")
        harness.approve(harness.workspace)
        await harness.drain()
        source_id = harness.state.list_sources()[0].source_id

        path.unlink()
        with pytest.raises(Exception, match="unavailable"):
            await call_tool(server, "open_source", source_id=source_id)
        assert harness.opener.opened == []


class TestReadOnlyToolsNeverOpen:
    async def test_no_read_only_tool_opens_a_file(
        self, server: FastMCP, harness: Harness
    ) -> None:
        await seed(harness, {"notes.md": "Searchable body content."})
        source_id = harness.state.list_sources()[0].source_id

        await call_tool(server, "search_local_knowledge", query="searchable")
        await call_tool(server, "get_source_context", source_id=source_id)
        await call_tool(server, "list_recent_sources", limit=5)
        assert harness.opener.opened == []

    async def test_listing_the_tool_surface_opens_nothing(
        self, server: FastMCP, harness: Harness
    ) -> None:
        await seed(harness, {"notes.md": "Body content."})
        await server.list_tools()
        assert harness.opener.opened == []


class TestStatusParity:
    async def test_both_interfaces_see_the_same_indexed_source_count(
        self, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        await seed(harness, {"a.md": "One.", "b.md": "Two."})
        rest = (await client.get(f"{API_PREFIX}/status", headers=AUTH)).json()
        snapshot = await harness.services.status.snapshot()
        assert rest["source_count"] == snapshot.source_count
        assert rest["chunk_count"] == snapshot.chunk_count
