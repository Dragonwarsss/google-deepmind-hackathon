"""MCP over Streamable HTTP, mounted on the same loopback port as REST.

The daemon transport must use the same binding and the same bearer token as REST.
These tests drive the mounted ASGI app through a real MCP client session, so the
protocol handshake is exercised rather than assumed.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from local_knowledge.interfaces.http.app import MCP_PREFIX, create_app
from tests.conftest import Harness

AUTH = {"Authorization": "Bearer test-token"}
BASE_URL = "http://127.0.0.1"
MCP_URL = f"{BASE_URL}{MCP_PREFIX}/"

EXPECTED_TOOLS = {
    "search_local_knowledge",
    "get_source_context",
    "list_recent_sources",
    "open_source",
}


@pytest.fixture
def app(harness: Harness) -> FastAPI:
    return create_app(harness.services)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as http:
        yield http


class TestMountedTransport:
    async def test_the_transport_is_mounted(self, app: FastAPI) -> None:
        assert any(getattr(route, "path", None) == MCP_PREFIX for route in app.routes)

    async def test_an_unauthenticated_request_is_rejected(
        self, client: httpx.AsyncClient
    ) -> None:
        response = await client.post(MCP_URL, json={"jsonrpc": "2.0", "method": "ping"})
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "authentication_failed"

    @pytest.mark.parametrize(
        "header",
        [
            {},
            {"Authorization": "Bearer wrong-token"},
            {"Authorization": "Basic test-token"},
            {"Authorization": "Bearer"},
        ],
    )
    async def test_malformed_or_wrong_credentials_are_rejected(
        self, client: httpx.AsyncClient, header: dict[str, str]
    ) -> None:
        response = await client.post(
            MCP_URL, json={"jsonrpc": "2.0", "method": "ping"}, headers=header
        )
        assert response.status_code == 401

    async def test_rest_and_mcp_share_one_credential(self, app: FastAPI) -> None:
        # One token opens both surfaces, so there is a single secret to protect.
        async with serve(app) as url:
            base = url.removesuffix(f"{MCP_PREFIX}/")
            async with httpx.AsyncClient(base_url=base) as http:
                assert (await http.get("/v1/status", headers=AUTH)).status_code == 200
            async with mcp_session(url) as session:
                assert (await session.list_tools()).tools

    async def test_the_transport_is_absent_when_not_mounted(
        self, harness: Harness
    ) -> None:
        bare = create_app(harness.services, mount_mcp=False)
        assert not any(
            getattr(route, "path", None) == MCP_PREFIX for route in bare.routes
        )


@asynccontextmanager
async def serve(app: FastAPI) -> AsyncIterator[str]:
    """Run the app on a real loopback socket and yield its MCP endpoint URL.

    Streamable HTTP keeps a server-sent-event stream open. `httpx.ASGITransport`
    buffers responses instead of streaming them, so the session is torn down before
    the handshake completes. A real socket is required to exercise the transport,
    and binding to port zero keeps it on loopback without a fixed port.
    """
    config = uvicorn.Config(
        app, host="127.0.0.1", port=0, log_config=None, access_log=False
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            if task.done():
                task.result()
            await asyncio.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}{MCP_PREFIX}/"
    finally:
        server.should_exit = True
        await task


@asynccontextmanager
async def mcp_session(url: str) -> AsyncIterator[ClientSession]:
    async with (
        streamablehttp_client(url, headers=AUTH) as (read, write, _),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        yield session


class TestProtocolSession:
    """Drive a real MCP client session over the mounted transport."""

    async def test_a_session_initializes_and_lists_the_documented_tools(
        self, app: FastAPI
    ) -> None:
        async with serve(app) as url, mcp_session(url) as session:
            tools = await session.list_tools()
        assert {tool.name for tool in tools.tools} == EXPECTED_TOOLS

    async def test_a_search_over_http_matches_the_application_result(
        self, app: FastAPI, harness: Harness
    ) -> None:
        (harness.workspace / "invoices.md").write_text(
            "Quarterly invoice reconciliation procedure.", encoding="utf-8"
        )
        harness.approve(harness.workspace)
        await harness.drain()

        async with serve(app) as url, mcp_session(url) as session:
            result = await session.call_tool(
                "search_local_knowledge", {"query": "invoice reconciliation"}
            )
        assert not result.isError
        assert result.structuredContent is not None
        names = [item["display_name"] for item in result.structuredContent["result"]]
        assert names[:1] == ["invoices.md"]

    async def test_context_over_http_returns_indexed_text(
        self, app: FastAPI, harness: Harness
    ) -> None:
        (harness.workspace / "notes.md").write_text(
            "Body content for the context tool.", encoding="utf-8"
        )
        harness.approve(harness.workspace)
        await harness.drain()
        source_id = harness.state.list_sources()[0].source_id

        async with serve(app) as url, mcp_session(url) as session:
            result = await session.call_tool(
                "get_source_context", {"source_id": source_id}
            )
        assert not result.isError
        assert result.structuredContent is not None
        assert result.structuredContent["chunks"]

    async def test_open_source_over_http_still_validates(
        self, app: FastAPI, harness: Harness
    ) -> None:
        async with serve(app) as url, mcp_session(url) as session:
            result = await session.call_tool("open_source", {"source_id": "nope"})
        assert result.isError
        assert harness.opener.opened == []

    async def test_an_unauthenticated_session_cannot_be_established(
        self, app: FastAPI
    ) -> None:
        async with serve(app) as url:
            with pytest.raises(BaseException):  # noqa: B017
                async with (
                    streamablehttp_client(url) as (read, write, _),
                    ClientSession(read, write) as session,
                ):
                    await session.initialize()
