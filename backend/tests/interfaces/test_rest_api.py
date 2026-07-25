"""The REST interface: auth, validation, error mapping, and response shape."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from local_knowledge.interfaces.http.app import API_PREFIX, create_app
from tests.conftest import Harness

AUTH = {"Authorization": "Bearer test-token"}


def write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


@pytest.fixture
def app(harness: Harness) -> FastAPI:
    return create_app(harness.services)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1"
    ) as http_client:
        yield http_client


class TestHealth:
    async def test_health_needs_no_authentication(
        self, client: httpx.AsyncClient
    ) -> None:
        response = await client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}

    async def test_health_exposes_no_counts_or_configuration(
        self, client: httpx.AsyncClient
    ) -> None:
        body = response_body = (await client.get("/health")).json()
        assert set(body) == {"status"}
        assert "source_count" not in response_body


class TestAuthentication:
    @pytest.mark.parametrize(
        ("method", "path", "payload"),
        [
            ("post", "/search", {"query": "x"}),
            ("get", "/status", None),
            ("get", "/sources", None),
            ("post", "/sources", {"path": "/tmp"}),
            ("post", "/sources/source-id/open", None),
            ("delete", "/sources/some-root", None),
            ("get", "/settings", None),
            ("put", "/settings", {"extensions": [".md"]}),
            ("post", "/index/rescan", {}),
            ("post", "/index/pause", None),
            ("post", "/index/resume", None),
        ],
    )
    async def test_every_versioned_endpoint_requires_a_token(
        self,
        client: httpx.AsyncClient,
        method: str,
        path: str,
        payload: dict[str, object] | None,
    ) -> None:
        response = await client.request(
            method.upper(), f"{API_PREFIX}{path}", json=payload
        )
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "authentication_failed"

    @pytest.mark.parametrize(
        "header",
        [
            {},
            {"Authorization": "Bearer"},
            {"Authorization": "Bearer "},
            {"Authorization": "test-token"},
            {"Authorization": "Basic test-token"},
            {"Authorization": "Bearer wrong-token"},
        ],
    )
    async def test_malformed_or_wrong_credentials_are_rejected(
        self, client: httpx.AsyncClient, header: dict[str, str]
    ) -> None:
        response = await client.get(f"{API_PREFIX}/status", headers=header)
        assert response.status_code == 401

    async def test_the_scheme_is_case_insensitive(
        self, client: httpx.AsyncClient
    ) -> None:
        response = await client.get(
            f"{API_PREFIX}/status", headers={"Authorization": "bearer test-token"}
        )
        assert response.status_code == 200


class TestCors:
    async def test_no_cross_origin_header_is_returned(
        self, client: httpx.AsyncClient
    ) -> None:
        response = await client.get(
            f"{API_PREFIX}/status",
            headers={**AUTH, "Origin": "https://evil.example"},
        )
        assert response.status_code == 200
        assert "access-control-allow-origin" not in response.headers


class TestSearchEndpoint:
    async def test_a_search_returns_source_oriented_results(
        self, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        write(harness.workspace / "invoices.md", "Quarterly invoice reconciliation.")
        harness.approve(harness.workspace)
        await harness.drain()

        response = await client.post(
            f"{API_PREFIX}/search",
            json={"query": "invoice reconciliation", "limit": 5},
            headers=AUTH,
        )
        assert response.status_code == 200
        results = response.json()["results"]
        assert results
        assert results[0]["display_name"] == "invoices.md"
        assert results[0]["canonical_uri"].startswith("file://")

    async def test_no_result_carries_an_embedding_or_a_trusted_state_path(
        self, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        write(harness.workspace / "notes.md", "Body content here.")
        root = harness.approve(harness.workspace)
        await harness.drain()

        response = await client.post(
            f"{API_PREFIX}/search", json={"query": "body content"}, headers=AUTH
        )
        payload = response.text
        assert "embedding" not in payload
        # `canonical_path` is the trusted-state field and must never ship; the
        # `canonical_uri` is a documented contract field, and every URI it returns
        # has to stay inside a folder the user approved.
        assert "canonical_path" not in payload
        for result in response.json()["results"]:
            assert result["canonical_uri"].startswith(
                Path(root.canonical_path).as_uri()
            )

    @pytest.mark.parametrize(
        "payload",
        [
            {},
            {"query": ""},
            {"query": "x", "limit": 0},
            {"query": "x", "limit": 51},
            {"query": "x", "limit": -1},
            {"query": "x", "unexpected": True},
        ],
    )
    async def test_invalid_requests_are_rejected(
        self, client: httpx.AsyncClient, payload: dict[str, object]
    ) -> None:
        response = await client.post(f"{API_PREFIX}/search", json=payload, headers=AUTH)
        assert response.status_code == 422

    async def test_an_unapproved_root_filter_is_rejected(
        self, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        write(harness.workspace / "notes.md", "Body content.")
        harness.approve(harness.workspace)
        await harness.drain()

        response = await client.post(
            f"{API_PREFIX}/search",
            json={"query": "body", "root_ids": ["not-a-root"]},
            headers=AUTH,
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_error"


class TestSourcesEndpoint:
    async def test_listing_returns_roots_and_suggestions(
        self, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        harness.approve(harness.workspace)
        response = await client.get(f"{API_PREFIX}/sources", headers=AUTH)
        assert response.status_code == 200
        body = response.json()
        assert len(body["roots"]) == 1
        assert [s["display_path"] for s in body["suggestions"]] == [
            "~/Documents",
            "~/Downloads",
        ]

    async def test_a_root_response_exposes_a_display_path_not_a_raw_path(
        self, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        harness.approve(harness.workspace)
        body = (await client.get(f"{API_PREFIX}/sources", headers=AUTH)).json()
        assert "canonical_path" not in body["roots"][0]
        assert body["roots"][0]["display_path"]

    async def test_approving_a_folder_queues_a_scan(
        self, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        write(harness.workspace / "notes.md", "Body content.")
        response = await client.post(
            f"{API_PREFIX}/sources", json={"path": str(harness.workspace)}, headers=AUTH
        )
        assert response.status_code == 201
        assert response.json()["enabled"] is True
        assert harness.state.active_and_queued_jobs()[1] >= 1

    async def test_a_missing_folder_is_reported_as_a_path_failure(
        self, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        response = await client.post(
            f"{API_PREFIX}/sources",
            json={"path": str(harness.workspace / "absent")},
            headers=AUTH,
        )
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "unsafe_path"

    async def test_an_overlapping_folder_is_a_conflict(
        self, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        nested = harness.workspace / "inner"
        nested.mkdir()
        await client.post(
            f"{API_PREFIX}/sources", json={"path": str(harness.workspace)}, headers=AUTH
        )
        response = await client.post(
            f"{API_PREFIX}/sources", json={"path": str(nested)}, headers=AUTH
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "root_overlap"

    async def test_removing_a_root_deletes_its_derived_state(
        self, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        write(harness.workspace / "notes.md", "Body content.")
        root = harness.approve(harness.workspace)
        await harness.drain()

        response = await client.delete(
            f"{API_PREFIX}/sources/{root.root_id}", headers=AUTH
        )
        assert response.status_code == 200
        assert harness.index.documents == {}

    async def test_removing_an_unknown_root_is_a_not_found(
        self, client: httpx.AsyncClient
    ) -> None:
        response = await client.delete(f"{API_PREFIX}/sources/nope", headers=AUTH)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "root_not_found"


class TestOpenSourceEndpoint:
    async def test_an_indexed_source_is_opened_after_validation(
        self, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        target = write(harness.workspace / "notes.md", "Body content.")
        harness.approve(harness.workspace)
        await harness.drain()
        source_id = harness.state.list_sources()[0].source_id

        response = await client.post(
            f"{API_PREFIX}/sources/{source_id}/open", headers=AUTH
        )

        assert response.status_code == 200
        assert response.json() == {"accepted": True, "queued_jobs": 0}
        assert "path" not in response.text
        assert harness.opener.opened == [target.resolve()]

    async def test_an_unknown_identifier_opens_nothing(
        self, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        response = await client.post(
            f"{API_PREFIX}/sources/not-an-indexed-source/open", headers=AUTH
        )

        assert response.status_code == 404
        assert response.json()["error"]["code"] == "source_not_found"
        assert harness.opener.opened == []

    async def test_a_caller_cannot_smuggle_a_path_in_the_request_body(
        self, client: httpx.AsyncClient, harness: Harness, tmp_path: Path
    ) -> None:
        target = write(harness.workspace / "notes.md", "Body content.")
        harness.approve(harness.workspace)
        await harness.drain()
        source_id = harness.state.list_sources()[0].source_id
        outside = write(tmp_path / "outside.md", "Private content.")

        response = await client.post(
            f"{API_PREFIX}/sources/{source_id}/open",
            json={"path": str(outside)},
            headers=AUTH,
        )

        assert response.status_code == 200
        assert harness.opener.opened == [target.resolve()]
        assert outside not in harness.opener.opened

    async def test_a_missing_file_is_not_opened(
        self, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        target = write(harness.workspace / "notes.md", "Body content.")
        harness.approve(harness.workspace)
        await harness.drain()
        source_id = harness.state.list_sources()[0].source_id
        target.unlink()

        response = await client.post(
            f"{API_PREFIX}/sources/{source_id}/open", headers=AUTH
        )

        assert response.status_code == 403
        assert response.json()["error"]["code"] == "unsafe_path"
        assert harness.opener.opened == []


class TestSettingsEndpoint:
    async def test_settings_round_trip(self, client: httpx.AsyncClient) -> None:
        response = await client.put(
            f"{API_PREFIX}/settings",
            json={
                "extensions": [".md", ".txt"],
                "max_file_bytes": 4096,
                "shortcut": "option+space",
            },
            headers=AUTH,
        )
        assert response.status_code == 200
        assert response.json()["extensions"] == [".md", ".txt"]

        reloaded = await client.get(f"{API_PREFIX}/settings", headers=AUTH)
        assert reloaded.json()["max_file_bytes"] == 4096
        assert reloaded.json()["shortcut"] == "option+space"

    async def test_an_empty_allowlist_is_rejected(
        self, client: httpx.AsyncClient
    ) -> None:
        response = await client.put(
            f"{API_PREFIX}/settings", json={"extensions": []}, headers=AUTH
        )
        assert response.status_code == 422

    async def test_changing_the_allowlist_queues_a_reconciliation(
        self, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        harness.approve(harness.workspace)
        await harness.drain()
        assert harness.state.active_and_queued_jobs()[1] == 0

        await client.put(
            f"{API_PREFIX}/settings", json={"extensions": [".md"]}, headers=AUTH
        )
        assert harness.state.active_and_queued_jobs()[1] >= 1

    async def test_settings_never_expose_a_token(
        self, client: httpx.AsyncClient
    ) -> None:
        body = (await client.get(f"{API_PREFIX}/settings", headers=AUTH)).text
        assert "test-token" not in body
        assert "test-password" not in body


class TestIndexControl:
    async def test_pause_and_resume_are_reflected_in_settings(
        self, client: httpx.AsyncClient
    ) -> None:
        paused = await client.post(f"{API_PREFIX}/index/pause", headers=AUTH)
        assert paused.json()["indexing_paused"] is True
        resumed = await client.post(f"{API_PREFIX}/index/resume", headers=AUTH)
        assert resumed.json()["indexing_paused"] is False

    async def test_rescan_without_a_root_queues_every_root(
        self, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        first = harness.workspace / "one"
        second = harness.workspace / "two"
        first.mkdir()
        second.mkdir()
        harness.services.sources.approve_root(first)
        harness.services.sources.approve_root(second)

        response = await client.post(
            f"{API_PREFIX}/index/rescan", json={}, headers=AUTH
        )
        assert response.status_code == 200
        assert response.json()["queued_jobs"] == 2

    async def test_rescan_of_one_root_queues_only_that_root(
        self, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        root = harness.services.sources.approve_root(harness.workspace)
        response = await client.post(
            f"{API_PREFIX}/index/rescan", json={"root_id": root.root_id}, headers=AUTH
        )
        assert response.json()["queued_jobs"] == 1

    async def test_rescan_of_an_unknown_root_is_a_not_found(
        self, client: httpx.AsyncClient
    ) -> None:
        response = await client.post(
            f"{API_PREFIX}/index/rescan", json={"root_id": "nope"}, headers=AUTH
        )
        assert response.status_code == 404


class TestStatusEndpoint:
    async def test_the_status_payload_is_complete(
        self, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        write(harness.workspace / "notes.md", "Body content.")
        harness.approve(harness.workspace)
        await harness.drain()

        body = (await client.get(f"{API_PREFIX}/status", headers=AUTH)).json()
        assert set(body) >= {
            "service",
            "sqlite",
            "elasticsearch",
            "ollama",
            "watcher",
            "source_count",
            "chunk_count",
            "index_size_bytes",
            "active_jobs",
            "queued_jobs",
            "failures",
            "last_scan_at",
            "indexing_paused",
            "schema_version",
            "chunking_version",
            "embedding_model",
        }
        assert body["source_count"] == 1

    async def test_status_reveals_no_secret_or_path(
        self, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        harness.approve(harness.workspace)
        body = (await client.get(f"{API_PREFIX}/status", headers=AUTH)).text
        assert "test-token" not in body
        assert "test-password" not in body
        assert str(harness.workspace) not in body


class TestErrorShape:
    async def test_errors_use_a_uniform_code_and_message_envelope(
        self, client: httpx.AsyncClient
    ) -> None:
        response = await client.delete(f"{API_PREFIX}/sources/nope", headers=AUTH)
        body = response.json()
        assert set(body) == {"error"}
        assert set(body["error"]) == {"code", "message"}

    async def test_no_error_body_contains_a_traceback(
        self, client: httpx.AsyncClient, harness: Harness
    ) -> None:
        response = await client.post(
            f"{API_PREFIX}/sources",
            json={"path": str(harness.workspace / "absent")},
            headers=AUTH,
        )
        assert "Traceback" not in response.text
        assert 'File "' not in response.text


class TestOpenApi:
    async def test_the_schema_is_versioned_and_interactive_docs_are_disabled(
        self, client: httpx.AsyncClient
    ) -> None:
        assert (await client.get(f"{API_PREFIX}/openapi.json")).status_code == 200
        assert (await client.get("/docs")).status_code == 404
        assert (await client.get("/redoc")).status_code == 404

    async def test_every_documented_endpoint_is_present(
        self, client: httpx.AsyncClient
    ) -> None:
        schema = (await client.get(f"{API_PREFIX}/openapi.json")).json()
        assert set(schema["paths"]) == {
            "/health",
            f"{API_PREFIX}/search",
            f"{API_PREFIX}/status",
            f"{API_PREFIX}/sources",
            f"{API_PREFIX}/sources/{{root_id}}",
            f"{API_PREFIX}/sources/{{source_id}}/open",
            f"{API_PREFIX}/settings",
            f"{API_PREFIX}/index/rescan",
            f"{API_PREFIX}/index/pause",
            f"{API_PREFIX}/index/resume",
        }
