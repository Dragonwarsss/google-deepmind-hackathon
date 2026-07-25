"""Search, context expansion, recent sources, and validated opening."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from local_knowledge.application.search.service import (
    MAX_CONTEXT_NEIGHBORS,
    SearchService,
)
from local_knowledge.domain.errors import (
    DependencyUnavailableError,
    PathSecurityError,
    SourceNotFoundError,
    ValidationError,
)
from local_knowledge.domain.models import HealthState, SearchQuery, Settings
from tests.conftest import Harness
from tests.doubles import RefusingOpener


def write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


async def seed(harness: Harness, files: dict[str, str]) -> None:
    for name, content in files.items():
        write(harness.workspace / name, content)
    harness.approve(harness.workspace)
    await harness.drain()


class TestSearch:
    async def test_a_lexical_match_is_returned(self, harness: Harness) -> None:
        await seed(
            harness,
            {
                "invoices.md": "The quarterly invoice reconciliation procedure.",
                "recipes.md": "How to braise short ribs slowly.",
            },
        )
        results = await harness.services.search.search(
            SearchQuery(text="invoice reconciliation")
        )
        assert [result.display_name for result in results][:1] == ["invoices.md"]

    async def test_results_carry_the_snippet_and_matched_chunk(
        self, harness: Harness
    ) -> None:
        await seed(harness, {"notes.md": "Kubernetes ingress configuration notes."})
        results = await harness.services.search.search(SearchQuery(text="ingress"))
        assert results
        assert "ingress" in results[0].snippet.lower()
        assert results[0].matched_chunk_id
        assert results[0].canonical_uri.startswith("file://")

    async def test_the_limit_is_honored(self, harness: Harness) -> None:
        await seed(
            harness,
            {f"doc{i}.md": f"Shared keyword document number {i}." for i in range(8)},
        )
        results = await harness.services.search.search(
            SearchQuery(text="shared keyword", limit=3)
        )
        assert len(results) == 3

    async def test_one_result_per_source(self, harness: Harness) -> None:
        body = "\n\n".join(
            f"Recurring keyword paragraph {index} "
            + " ".join(f"filler{n}" for n in range(60))
            for index in range(20)
        )
        await seed(harness, {"long.md": body})
        results = await harness.services.search.search(
            SearchQuery(text="recurring keyword")
        )
        assert len(results) == 1
        assert results[0].supporting_chunk_ids

    async def test_a_filter_that_excludes_everything_returns_nothing(
        self, harness: Harness
    ) -> None:
        await seed(harness, {"notes.md": "Content about gardening."})
        results = await harness.services.search.search(
            SearchQuery(text="gardening", extensions=(".pptx",))
        )
        assert results == ()

    async def test_a_lexically_unrelated_query_still_returns_nearest_neighbors(
        self, harness: Harness
    ) -> None:
        # Approximate kNN has no relevance threshold: it returns the k nearest
        # vectors regardless of distance. Ranking is a relative ordering, not a
        # calibrated probability, so an empty result is not the expected outcome.
        await seed(harness, {"notes.md": "Content about gardening."})
        results = await harness.services.search.search(
            SearchQuery(text="zzzz unrelated term", limit=1)
        )
        assert [result.display_name for result in results] == ["notes.md"]

    async def test_search_with_no_approved_roots_returns_nothing(
        self, harness: Harness
    ) -> None:
        assert await harness.services.search.search(SearchQuery(text="anything")) == ()

    async def test_identical_queries_return_identical_ordering(
        self, harness: Harness
    ) -> None:
        await seed(
            harness,
            {f"doc{i}.md": f"Shared term content variant {i}." for i in range(6)},
        )
        query = SearchQuery(text="shared term")
        first = await harness.services.search.search(query)
        second = await harness.services.search.search(query)
        assert [r.source_id for r in first] == [r.source_id for r in second]


class TestFilters:
    async def test_the_extension_filter_is_applied(self, harness: Harness) -> None:
        await seed(
            harness,
            {
                "notes.md": "Shared keyword in markdown.",
                "notes.txt": "Shared keyword in plain text.",
            },
        )
        results = await harness.services.search.search(
            SearchQuery(text="shared keyword", extensions=(".txt",))
        )
        assert {result.extension for result in results} == {".txt"}

    async def test_the_root_filter_is_applied(self, harness: Harness) -> None:
        first = harness.workspace / "one"
        second = harness.workspace / "two"
        write(first / "a.md", "Shared keyword content here.")
        write(second / "b.md", "Shared keyword content here too.")
        root_one = harness.approve(first)
        harness.approve(second)
        await harness.drain()

        results = await harness.services.search.search(
            SearchQuery(text="shared keyword", root_ids=(root_one.root_id,))
        )
        assert {result.display_name for result in results} == {"a.md"}

    async def test_an_unapproved_root_id_is_rejected(self, harness: Harness) -> None:
        await seed(harness, {"a.md": "Content here."})
        with pytest.raises(ValidationError, match="not available"):
            await harness.services.search.search(
                SearchQuery(text="content", root_ids=("not-a-real-root",))
            )

    async def test_date_filters_bound_the_results(self, harness: Harness) -> None:
        await seed(harness, {"notes.md": "Shared keyword content."})
        source = harness.state.list_sources()[0]

        inside = await harness.services.search.search(
            SearchQuery(
                text="shared keyword",
                modified_after=source.modified_at - timedelta(days=1),
                modified_before=source.modified_at + timedelta(days=1),
            )
        )
        assert inside

        outside = await harness.services.search.search(
            SearchQuery(
                text="shared keyword",
                modified_after=source.modified_at + timedelta(days=1),
            )
        )
        assert outside == ()

    async def test_date_bounds_are_inclusive(self, harness: Harness) -> None:
        await seed(harness, {"notes.md": "Shared keyword content."})
        source = harness.state.list_sources()[0]
        results = await harness.services.search.search(
            SearchQuery(
                text="shared keyword",
                modified_after=source.modified_at,
                modified_before=source.modified_at,
            )
        )
        assert results

    async def test_a_disabled_root_is_excluded_from_the_default_scope(
        self, harness: Harness
    ) -> None:
        await seed(harness, {"notes.md": "Shared keyword content."})
        root = harness.services.sources.list_roots()[0]
        harness.state.update_root(replace(root, enabled=False))
        assert (
            await harness.services.search.search(SearchQuery(text="shared keyword"))
            == ()
        )


class TestEmbeddingDependency:
    async def test_search_fails_loudly_when_the_embedder_is_unavailable(
        self, harness: Harness
    ) -> None:
        await seed(harness, {"notes.md": "Content here."})
        harness.embedder._health = HealthState.UNAVAILABLE
        # Silently degrading to lexical-only would change results without saying so.
        with pytest.raises(DependencyUnavailableError):
            await harness.services.search.search(SearchQuery(text="content"))


class TestSourceContext:
    async def test_context_returns_the_matched_chunk_and_its_neighbors(
        self, harness: Harness
    ) -> None:
        body = "\n\n".join(
            f"Paragraph {index} " + " ".join(f"w{n}" for n in range(60))
            for index in range(12)
        )
        await seed(harness, {"long.md": body})
        results = await harness.services.search.search(SearchQuery(text="Paragraph 5"))
        assert results

        context = await harness.services.search.source_context(
            results[0].source_id, (results[0].matched_chunk_id,), neighbors=1
        )
        assert context.source_id == results[0].source_id
        assert len(context.chunks) >= 1
        assert [chunk.ordinal for chunk in context.chunks] == sorted(
            chunk.ordinal for chunk in context.chunks
        )

    async def test_context_never_exposes_embeddings(self, harness: Harness) -> None:
        await seed(harness, {"notes.md": "Content here for context."})
        source_id = harness.state.list_sources()[0].source_id
        context = await harness.services.search.source_context(source_id)
        assert context.chunks
        assert all(chunk.embedding == () for chunk in context.chunks)

    async def test_the_neighbor_count_is_bounded(self, harness: Harness) -> None:
        body = "\n\n".join(
            f"Paragraph {index} " + " ".join(f"w{n}" for n in range(60))
            for index in range(40)
        )
        await seed(harness, {"long.md": body})
        source_id = harness.state.list_sources()[0].source_id

        generous = await harness.services.search.source_context(
            source_id, (), neighbors=1000
        )
        capped = await harness.services.search.source_context(
            source_id, (), neighbors=MAX_CONTEXT_NEIGHBORS
        )
        assert len(generous.chunks) == len(capped.chunks)

    async def test_a_negative_neighbor_count_is_rejected(
        self, harness: Harness
    ) -> None:
        await seed(harness, {"notes.md": "Content here."})
        source_id = harness.state.list_sources()[0].source_id
        with pytest.raises(ValidationError, match="cannot be negative"):
            await harness.services.search.source_context(source_id, (), neighbors=-1)

    async def test_an_unknown_source_is_reported(self, harness: Harness) -> None:
        with pytest.raises(SourceNotFoundError, match="not in the index"):
            await harness.services.search.source_context("nope")

    async def test_a_failed_source_has_no_context(self, harness: Harness) -> None:
        (harness.workspace / "broken.pdf").write_bytes(b"not a pdf")
        harness.approve(harness.workspace)
        await harness.drain()
        source_id = harness.state.list_sources()[0].source_id
        with pytest.raises(SourceNotFoundError, match="not currently indexed"):
            await harness.services.search.source_context(source_id)


class TestRecentSources:
    async def test_the_most_recent_source_comes_first(self, harness: Harness) -> None:
        await seed(harness, {"old.md": "Older content.", "new.md": "Newer content."})
        sources = {s.display_name: s for s in harness.state.list_sources()}
        harness.state.upsert_source(
            replace(
                sources["new.md"],
                modified_at=datetime(2030, 1, 1, tzinfo=UTC),
            )
        )
        recent = harness.services.search.recent_sources(10)
        assert recent[0].display_name == "new.md"

    async def test_the_limit_is_validated(self, harness: Harness) -> None:
        await seed(harness, {"a.md": "Content."})
        for invalid in (0, -1, 51):
            with pytest.raises(ValidationError, match="between 1 and 50"):
                harness.services.search.recent_sources(invalid)

    async def test_filters_are_applied(self, harness: Harness) -> None:
        await seed(harness, {"a.md": "Markdown.", "b.txt": "Plain text."})
        recent = harness.services.search.recent_sources(10, (), (".txt",))
        assert [source.display_name for source in recent] == ["b.txt"]

    async def test_an_unapproved_root_is_rejected(self, harness: Harness) -> None:
        await seed(harness, {"a.md": "Content."})
        with pytest.raises(ValidationError, match="not available"):
            harness.services.search.recent_sources(10, ("nope",))

    def test_no_approved_roots_yields_nothing(self, harness: Harness) -> None:
        assert harness.services.search.recent_sources(10) == ()


class TestOpenSource:
    async def test_an_indexed_source_is_opened(self, harness: Harness) -> None:
        target = write(harness.workspace / "notes.md", "Content here.")
        harness.approve(harness.workspace)
        await harness.drain()
        source_id = harness.state.list_sources()[0].source_id

        opened = await harness.services.search.open_source(source_id)
        assert opened.source_id == source_id
        assert harness.opener.opened == [target.resolve()]

    async def test_an_unknown_source_is_never_opened(self, harness: Harness) -> None:
        with pytest.raises(SourceNotFoundError):
            await harness.services.search.open_source("nope")
        assert harness.opener.opened == []

    async def test_a_deleted_file_is_not_opened(self, harness: Harness) -> None:
        target = write(harness.workspace / "notes.md", "Content here.")
        harness.approve(harness.workspace)
        await harness.drain()
        source_id = harness.state.list_sources()[0].source_id

        target.unlink()
        with pytest.raises(PathSecurityError, match="unavailable"):
            await harness.services.search.open_source(source_id)
        assert harness.opener.opened == []

    async def test_a_file_replaced_by_a_symlink_is_not_opened(
        self, harness: Harness, tmp_path: Path
    ) -> None:
        target = write(harness.workspace / "notes.md", "Content here.")
        harness.approve(harness.workspace)
        await harness.drain()
        source_id = harness.state.list_sources()[0].source_id

        # Swap the indexed file for a link to something outside the root.
        outside = tmp_path / "outside.md"
        outside.write_text("private", encoding="utf-8")
        target.unlink()
        target.symlink_to(outside)

        with pytest.raises(PathSecurityError, match="Symbolic-link"):
            await harness.services.search.open_source(source_id)
        assert harness.opener.opened == []

    async def test_a_source_whose_root_was_removed_is_not_opened(
        self, harness: Harness
    ) -> None:
        write(harness.workspace / "notes.md", "Content here.")
        root = harness.approve(harness.workspace)
        await harness.drain()
        source = harness.state.list_sources()[0]

        stored = harness.state.get_root(root.root_id)
        assert stored is not None
        harness.state.update_root(replace(stored, enabled=False))
        with pytest.raises(PathSecurityError, match="no longer approved"):
            await harness.services.search.open_source(source.source_id)

    async def test_a_type_removed_from_the_allowlist_is_not_opened(
        self, harness: Harness
    ) -> None:
        write(harness.workspace / "notes.md", "Content here.")
        harness.approve(harness.workspace)
        await harness.drain()
        source_id = harness.state.list_sources()[0].source_id

        harness.services.sources.update_settings(Settings(extensions=(".pdf",)))
        with pytest.raises(PathSecurityError, match="no longer allowed"):
            await harness.services.search.open_source(source_id)
        assert harness.opener.opened == []

    async def test_a_pending_source_is_not_opened(self, harness: Harness) -> None:
        write(harness.workspace / "notes.md", "Content here.")
        root = harness.approve(harness.workspace)
        await harness.services.indexing.scan_root(
            harness.services.indexing.require_root(root.root_id)
        )
        source_id = harness.state.list_sources()[0].source_id

        with pytest.raises(SourceNotFoundError, match="not currently indexed"):
            await harness.services.search.open_source(source_id)
        assert harness.opener.opened == []

    async def test_read_only_operations_never_reach_the_opener(
        self, harness: Harness
    ) -> None:
        """Search, context, and recent listing must not open anything."""
        await seed(harness, {"notes.md": "Searchable content here."})
        service = SearchService(
            state=harness.state,
            search_index=harness.index,
            embedder=harness.embedder,
            opener=RefusingOpener(),
        )
        source_id = harness.state.list_sources()[0].source_id

        await service.search(SearchQuery(text="searchable"))
        await service.source_context(source_id)
        service.recent_sources(10)
