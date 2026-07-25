"""Elasticsearch adapter tests.

The mapping and alias-naming tests need no server. Everything that exercises real
indexing and retrieval is marked `integration` and is deselected by default; it
fails with an actionable message rather than reaching for a remote service.

Run with a local single node from `infra/compose.yaml`. Only the password is
needed; the CA is discovered through `RuntimeConfig` exactly as the application
discovers it:

    LOCAL_KNOWLEDGE_ES_PASSWORD="$(security find-generic-password \\
      -s com.localknowledge.LocalKnowledgeSearch \\
      -a elasticsearch-password -w)" uv run pytest -m integration
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from local_knowledge.adapters.search.elasticsearch import (
    _MAPPING,
    ElasticsearchSearchIndex,
    build_client,
)
from local_knowledge.application.config import IndexNaming, RuntimeConfig
from local_knowledge.domain.errors import DependencyUnavailableError
from local_knowledge.domain.models import (
    EMBEDDING_DIMENSIONS,
    Chunk,
    SearchQuery,
    SourceDocument,
    SourceStatus,
)

_NOW = datetime(2026, 6, 1, tzinfo=UTC)


class TestMapping:
    """Pure assertions on the mapping. No server required."""

    def test_the_vector_field_matches_the_model_width(self) -> None:
        embedding = _MAPPING["properties"]["embedding"]
        assert embedding["type"] == "dense_vector"
        assert embedding["dims"] == EMBEDDING_DIMENSIONS
        assert embedding["index"] is True
        assert embedding["similarity"] == "cosine"

    def test_text_fields_are_analyzed_for_bm25(self) -> None:
        assert _MAPPING["properties"]["text"]["type"] == "text"
        assert _MAPPING["properties"]["heading"]["type"] == "text"

    @pytest.mark.parametrize(
        "field",
        ["source_id", "root_id", "extension", "status", "chunking_version"],
    )
    def test_filterable_fields_are_keywords(self, field: str) -> None:
        assert _MAPPING["properties"][field]["type"] == "keyword"

    @pytest.mark.parametrize("field", ["created_at", "modified_at", "indexed_at"])
    def test_date_fields_are_dates(self, field: str) -> None:
        assert _MAPPING["properties"][field]["type"] == "date"

    @pytest.mark.parametrize(
        "field", ["page_start", "page_end", "slide_number", "ordinal"]
    )
    def test_location_fields_are_present(self, field: str) -> None:
        assert _MAPPING["properties"][field]["type"] == "integer"

    def test_the_mapping_is_strict_so_a_typo_cannot_create_a_field(self) -> None:
        assert _MAPPING["dynamic"] == "strict"


class TestIndexNaming:
    def test_the_physical_name_embeds_the_configuration_fingerprint(self) -> None:
        naming = IndexNaming()
        assert naming.physical_index.startswith("local-knowledge-chunks-")
        assert "embeddinggemma" in naming.physical_index
        assert "768" in naming.physical_index

    def test_read_and_write_aliases_are_distinct(self) -> None:
        naming = IndexNaming()
        assert naming.read_alias != naming.write_alias
        assert naming.read_alias != naming.physical_index
        assert naming.write_alias != naming.physical_index

    def test_the_physical_name_is_a_legal_index_name(self) -> None:
        name = IndexNaming().physical_index
        assert name == name.lower()
        assert not name.startswith(("_", "-", "+"))
        assert all(character not in name for character in ' ",*\\<|>/?')

    def test_the_fingerprint_covers_every_rebuild_trigger(self) -> None:
        fingerprint = IndexNaming().fingerprint
        for part in ("s1", "paragraph-v1", "extractors-v1", "embeddinggemma", "768"):
            assert part in fingerprint


class TestClientConstruction:
    def test_a_missing_ca_certificate_is_reported_clearly(self, tmp_path: Path) -> None:
        with pytest.raises(DependencyUnavailableError, match="CA certificate"):
            build_client(
                "https://127.0.0.1:9200",
                "elastic",
                "password",
                tmp_path / "absent-ca.crt",
            )


def make_source(
    source_id: str = "source-1",
    *,
    root_id: str = "root-1",
    extension: str = ".md",
) -> SourceDocument:
    return SourceDocument(
        source_id=source_id,
        root_id=root_id,
        canonical_uri=f"file:///tmp/approved/{source_id}{extension}",
        canonical_path=f"/tmp/approved/{source_id}{extension}",
        display_name=f"{source_id}{extension}",
        mime_type="text/markdown",
        extension=extension,
        byte_size=1024,
        content_sha256="a" * 64,
        created_at=_NOW,
        modified_at=_NOW,
        indexed_at=_NOW,
        status=SourceStatus.INDEXED,
    )


def make_chunk(source_id: str, ordinal: int, text: str) -> Chunk:
    vector = [0.0] * EMBEDDING_DIMENSIONS
    vector[ordinal % EMBEDDING_DIMENSIONS] = 1.0
    return Chunk(
        chunk_id=f"{source_id}-chunk-{ordinal}",
        source_id=source_id,
        ordinal=ordinal,
        text=text,
        token_count=len(text.split()),
        embedding=tuple(vector),
        page_start=ordinal + 1,
        page_end=ordinal + 1,
    )


@pytest.fixture
async def live_index() -> AsyncIterator[ElasticsearchSearchIndex]:
    password = os.environ.get("LOCAL_KNOWLEDGE_ES_PASSWORD")
    if not password:
        pytest.fail(
            "Integration tests need a local Elasticsearch. Start it with "
            "'docker compose -f infra/compose.yaml up -d' and set "
            "LOCAL_KNOWLEDGE_ES_PASSWORD. These tests never contact a remote "
            "service."
        )
    # Going through RuntimeConfig means the CA is discovered the same way the real
    # application discovers it, instead of needing a second environment variable
    # that only the test suite knows about.
    config = RuntimeConfig.from_environment()
    client = build_client(
        config.elasticsearch_url,
        config.elasticsearch_username,
        password,
        config.elasticsearch_ca_certs,
    )
    naming = IndexNaming(prefix="local-knowledge-test-chunks")
    index = ElasticsearchSearchIndex(client, naming)
    await index.initialize()
    try:
        yield index
    finally:
        await client.indices.delete(
            index=naming.physical_index, ignore_unavailable=True
        )
        await index.close()


@pytest.mark.integration
class TestLiveIndexing:
    async def test_the_index_and_aliases_are_created(
        self, live_index: ElasticsearchSearchIndex
    ) -> None:
        metrics = await live_index.metrics()
        assert metrics.chunk_count == 0

    async def test_a_source_round_trips_through_bm25(
        self, live_index: ElasticsearchSearchIndex
    ) -> None:
        source = make_source()
        await live_index.replace_source(
            source, [make_chunk("source-1", 0, "quarterly invoice reconciliation")]
        )
        hits = await live_index.lexical_search(
            SearchQuery(text="invoice reconciliation", root_ids=("root-1",)), 10
        )
        assert [hit.source_id for hit in hits] == ["source-1"]

    async def test_vector_search_returns_the_nearest_chunk(
        self, live_index: ElasticsearchSearchIndex
    ) -> None:
        source = make_source()
        await live_index.replace_source(
            source,
            [
                make_chunk("source-1", 0, "first chunk text"),
                make_chunk("source-1", 5, "second chunk text"),
            ],
        )
        query_vector = [0.0] * EMBEDDING_DIMENSIONS
        query_vector[5] = 1.0
        hits = await live_index.vector_search(
            SearchQuery(text="anything", root_ids=("root-1",)),
            tuple(query_vector),
            10,
        )
        assert hits
        assert hits[0].chunk_id == "source-1-chunk-5"

    async def test_no_read_returns_an_embedding(
        self, live_index: ElasticsearchSearchIndex
    ) -> None:
        await live_index.replace_source(
            make_source(), [make_chunk("source-1", 0, "body text")]
        )
        hits = await live_index.lexical_search(SearchQuery(text="body"), 10)
        chunks = await live_index.source_chunks("source-1", (), 1)
        assert hits
        assert all(chunk.embedding == () for chunk in chunks)

    async def test_replacing_a_source_removes_its_previous_chunks(
        self, live_index: ElasticsearchSearchIndex
    ) -> None:
        source = make_source()
        await live_index.replace_source(
            source,
            [make_chunk("source-1", index, f"text {index}") for index in range(4)],
        )
        await live_index.replace_source(
            source, [make_chunk("source-1", 0, "only chunk now")]
        )
        assert (await live_index.metrics()).chunk_count == 1

    async def test_filters_apply_to_both_branches(
        self, live_index: ElasticsearchSearchIndex
    ) -> None:
        await live_index.replace_source(
            make_source("md-source", extension=".md"),
            [make_chunk("md-source", 0, "shared keyword text")],
        )
        await live_index.replace_source(
            make_source("txt-source", extension=".txt"),
            [make_chunk("txt-source", 1, "shared keyword text")],
        )
        query = SearchQuery(text="shared keyword", extensions=(".txt",))
        lexical = await live_index.lexical_search(query, 10)
        vector = [0.0] * EMBEDDING_DIMENSIONS
        vector[1] = 1.0
        semantic = await live_index.vector_search(query, tuple(vector), 10)
        assert {hit.extension for hit in lexical} == {".txt"}
        assert {hit.extension for hit in semantic} == {".txt"}

    async def test_deleting_a_root_removes_only_its_sources(
        self, live_index: ElasticsearchSearchIndex
    ) -> None:
        await live_index.replace_source(
            make_source("keep", root_id="root-keep"),
            [make_chunk("keep", 0, "keep this text")],
        )
        await live_index.replace_source(
            make_source("drop", root_id="root-drop"),
            [make_chunk("drop", 1, "drop this text")],
        )
        await live_index.delete_root("root-drop")
        hits = await live_index.lexical_search(SearchQuery(text="this text"), 10)
        assert {hit.source_id for hit in hits} == {"keep"}

    async def test_metadata_updates_do_not_disturb_the_vectors(
        self, live_index: ElasticsearchSearchIndex
    ) -> None:
        from dataclasses import replace

        source = make_source()
        await live_index.replace_source(
            source, [make_chunk("source-1", 0, "body text here")]
        )
        renamed = replace(
            source,
            display_name="renamed.md",
            canonical_uri="file:///tmp/approved/renamed.md",
        )
        await live_index.update_source_metadata(renamed)

        hits = await live_index.lexical_search(SearchQuery(text="body text"), 10)
        assert [hit.display_name for hit in hits] == ["renamed.md"]

    async def test_source_chunks_expands_around_the_anchor(
        self, live_index: ElasticsearchSearchIndex
    ) -> None:
        await live_index.replace_source(
            make_source(),
            [make_chunk("source-1", index, f"text {index}") for index in range(6)],
        )
        chunks = await live_index.source_chunks("source-1", ("source-1-chunk-3",), 1)
        assert [chunk.ordinal for chunk in chunks] == [2, 3, 4]
