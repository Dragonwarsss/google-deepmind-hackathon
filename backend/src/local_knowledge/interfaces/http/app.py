"""The loopback REST interface.

Every route validates its input, calls one application use case, and maps the
typed result. There are no database queries and no ranking decisions here, which
is what keeps REST and MCP answering identically.

CORS middleware is deliberately absent: no browser origin is allowed until a
future web client ships with an explicit allowlist.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Final

import uvicorn
from fastapi import APIRouter, Depends, FastAPI, status

from local_knowledge.application.config import RuntimeConfig
from local_knowledge.application.services import ApplicationServices
from local_knowledge.domain.models import Settings
from local_knowledge.interfaces.container import running_services
from local_knowledge.interfaces.http.auth import (
    BearerAuthAsgiGuard,
    BearerTokenGuard,
)
from local_knowledge.interfaces.http.errors import register_exception_handlers
from local_knowledge.interfaces.http.schemas import (
    AcceptedResponse,
    AddRootRequest,
    ErrorResponse,
    HealthResponse,
    RescanRequest,
    RootResponse,
    SearchRequest,
    SearchResponse,
    SearchResultResponse,
    SettingsResponse,
    SourcesResponse,
    StatusResponse,
    SuggestedRootResponse,
    UpdateSettingsRequest,
)
from local_knowledge.interfaces.mcp.server import create_mcp_server

API_PREFIX: Final = "/v1"
# MCP is a protocol of its own, so it is not versioned under the REST prefix.
MCP_PREFIX: Final = "/mcp"

_ERROR_RESPONSES: Final[dict[int | str, dict[str, object]]] = {
    status.HTTP_401_UNAUTHORIZED: {"model": ErrorResponse},
    status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ErrorResponse},
}


def build_router(services: ApplicationServices) -> APIRouter:
    guard = BearerTokenGuard(services.secrets)
    router = APIRouter(
        prefix=API_PREFIX,
        dependencies=[Depends(guard)],
        responses=_ERROR_RESPONSES,
    )

    @router.post("/search", response_model=SearchResponse)
    async def search(request: SearchRequest) -> SearchResponse:
        results = await services.search.search(request.to_domain())
        return SearchResponse(
            results=tuple(SearchResultResponse.from_domain(x) for x in results)
        )

    @router.get("/status", response_model=StatusResponse)
    async def read_status() -> StatusResponse:
        return StatusResponse.from_domain(await services.status.snapshot())

    @router.get("/sources", response_model=SourcesResponse)
    async def list_sources() -> SourcesResponse:
        return SourcesResponse(
            roots=tuple(
                RootResponse.from_domain(x) for x in services.sources.list_roots()
            ),
            suggestions=tuple(
                SuggestedRootResponse.from_domain(x)
                for x in services.sources.suggested_roots()
            ),
        )

    @router.post(
        "/sources",
        response_model=RootResponse,
        status_code=status.HTTP_201_CREATED,
    )
    async def add_source(request: AddRootRequest) -> RootResponse:
        root = services.sources.approve_root(
            Path(request.path),
            extensions=request.extensions,
            max_file_bytes=request.max_file_bytes,
        )
        services.worker.refresh_watches()
        services.indexing.enqueue_root_scan(root.root_id)
        return RootResponse.from_domain(root)

    @router.post(
        "/sources/{source_id}/open",
        response_model=AcceptedResponse,
    )
    async def open_source(source_id: str) -> AcceptedResponse:
        await services.search.open_source(source_id)
        return AcceptedResponse()

    @router.delete("/sources/{root_id}", response_model=AcceptedResponse)
    async def remove_source(root_id: str) -> AcceptedResponse:
        await services.sources.remove_root(root_id)
        services.worker.refresh_watches()
        return AcceptedResponse()

    @router.get("/settings", response_model=SettingsResponse)
    async def read_settings() -> SettingsResponse:
        return SettingsResponse.from_domain(services.sources.get_settings())

    @router.put("/settings", response_model=SettingsResponse)
    async def write_settings(request: UpdateSettingsRequest) -> SettingsResponse:
        current = services.sources.get_settings()
        updated = services.sources.update_settings(
            request.to_domain(indexing_paused=current.indexing_paused)
        )
        if updated.extensions != current.extensions:
            # The allowlist decides what belongs in the index, so a change to it
            # requires a reconciliation pass to add or retire sources.
            services.indexing.enqueue_all_root_scans()
        return SettingsResponse.from_domain(updated)

    @router.post("/index/rescan", response_model=AcceptedResponse)
    async def rescan(request: RescanRequest) -> AcceptedResponse:
        if request.root_id is None:
            jobs = services.indexing.enqueue_all_root_scans()
        else:
            root = services.indexing.require_root(request.root_id)
            jobs = (services.indexing.enqueue_root_scan(root.root_id),)
        return AcceptedResponse(queued_jobs=len(jobs))

    @router.post("/index/pause", response_model=SettingsResponse)
    async def pause_index() -> SettingsResponse:
        return SettingsResponse.from_domain(services.sources.pause_indexing())

    @router.post("/index/resume", response_model=SettingsResponse)
    async def resume_index() -> SettingsResponse:
        settings: Settings = services.sources.resume_indexing()
        return SettingsResponse.from_domain(settings)

    return router


def create_app(services: ApplicationServices, *, mount_mcp: bool = True) -> FastAPI:
    """Build the REST application, optionally serving MCP on the same port.

    Mounting MCP here is what lets the daemon expose Streamable HTTP under the
    same loopback binding and the same bearer token as REST, instead of opening a
    second listener with its own credential.
    """
    mcp_server = create_mcp_server(services) if mount_mcp else None
    mcp_asgi = mcp_server.streamable_http_app() if mcp_server is not None else None

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if mcp_server is None:
            yield
            return
        # The session manager owns MCP session state and must be running for the
        # duration of the server, not per request.
        async with mcp_server.session_manager.run():
            yield

    app = FastAPI(
        title="Local Knowledge Search",
        version="1",
        summary="Private local-first knowledge search bound to loopback",
        docs_url=None,
        redoc_url=None,
        openapi_url=f"{API_PREFIX}/openapi.json",
        lifespan=lifespan,
    )
    register_exception_handlers(app)

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        """Unauthenticated liveness only. Exposes no counts and no configuration."""
        return HealthResponse(status="ok")

    app.include_router(build_router(services))
    if mcp_asgi is not None:
        app.mount(MCP_PREFIX, BearerAuthAsgiGuard(mcp_asgi, services.secrets))
    return app


@asynccontextmanager
async def lifespan_app(config: RuntimeConfig) -> AsyncIterator[FastAPI]:
    async with running_services(config) as services:
        yield create_app(services)


def main() -> None:
    """Run the API on loopback only."""
    import asyncio

    config = RuntimeConfig.from_environment()

    async def serve() -> None:
        async with lifespan_app(config) as app:
            server = uvicorn.Server(
                uvicorn.Config(
                    app,
                    host=config.api_host,
                    port=config.api_port,
                    log_config=None,
                    access_log=False,
                )
            )
            await server.serve()

    asyncio.run(serve())
