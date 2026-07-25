"""Retrieval regression against a small, non-sensitive multilingual corpus.

Every document here is invented. The expectations assert *which sources* come back
for lexical, semantic, date, and extension queries, not exact scores: scores are
ranking artifacts, so pinning them would make the suite fail on any harmless
tuning change while catching nothing real.

A ranking change is expected to require a deliberate update to this file plus a
version bump, which is the point of keeping it checked in.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Final

import pytest

from local_knowledge.domain.models import SearchQuery
from tests.conftest import Harness

CORPUS: Final[dict[str, str]] = {
    "kubernetes-runbook.md": (
        "# Kubernetes rollout runbook\n\n"
        "Perform a rolling deployment of the ingress controller. Drain each node "
        "before restarting the pod. If the readiness probe fails, roll back to the "
        "previous replica set immediately.\n"
    ),
    "invoice-policy.md": (
        "# Invoice reconciliation policy\n\n"
        "Every supplier invoice must be matched against a purchase order before "
        "payment is released. Accounts payable reconciles discrepancies weekly and "
        "escalates anything over the approval threshold.\n"
    ),
    "sourdough-notes.txt": (
        "Sourdough baking notes.\n\n"
        "Feed the starter twice a day at room temperature. Autolyse the flour and "
        "water for one hour before adding salt. Bake with steam for the first "
        "fifteen minutes.\n"
    ),
    "politique-de-conges.md": (
        "# Politique de congés payés\n\n"
        "Chaque salarié acquiert deux jours et demi de congés payés par mois "
        "travaillé. Les demandes doivent être déposées un mois avant le départ "
        "souhaité et validées par le responsable hiérarchique.\n"
    ),
    "会議メモ.txt": (
        "四半期会議のメモ。\n\n"
        "新しい検索機能のロードマップについて議論しました。"
        "インデックスの再構築は次のリリースまでに完了する予定です。\n"
    ),
    "onboarding-checklist.md": (
        "# New engineer onboarding checklist\n\n"
        "Request laptop and keychain access on day one. Pair with a mentor for the "
        "first sprint. Read the deployment runbook before taking an on-call "
        "rotation.\n"
    ),
}


def source_names(results: tuple[object, ...]) -> list[str]:
    return [result.display_name for result in results]  # type: ignore[attr-defined]


@pytest.fixture
async def corpus(harness: Harness) -> Harness:
    for name, content in CORPUS.items():
        path = harness.workspace / name
        path.write_text(content, encoding="utf-8")
    harness.approve(harness.workspace)
    await harness.drain()
    assert len(harness.state.list_sources()) == len(CORPUS)
    return harness


class TestCorpusIntegrity:
    async def test_every_document_is_indexed(self, corpus: Harness) -> None:
        from local_knowledge.domain.models import SourceStatus

        sources = corpus.state.list_sources()
        assert {source.display_name for source in sources} == set(CORPUS)
        assert all(source.status is SourceStatus.INDEXED for source in sources)

    async def test_non_latin_filenames_and_content_survive(
        self, corpus: Harness
    ) -> None:
        names = {source.display_name for source in corpus.state.list_sources()}
        assert "会議メモ.txt" in names
        assert "politique-de-conges.md" in names


class TestLexicalQueries:
    @pytest.mark.parametrize(
        ("query", "expected"),
        [
            ("invoice reconciliation purchase order", "invoice-policy.md"),
            ("sourdough starter autolyse", "sourdough-notes.txt"),
            ("readiness probe replica set", "kubernetes-runbook.md"),
            ("onboarding mentor sprint", "onboarding-checklist.md"),
        ],
    )
    async def test_a_distinctive_phrase_finds_its_document(
        self, corpus: Harness, query: str, expected: str
    ) -> None:
        results = await corpus.services.search.search(SearchQuery(text=query, limit=3))
        assert source_names(results)[0] == expected

    async def test_a_french_query_finds_the_french_document(
        self, corpus: Harness
    ) -> None:
        results = await corpus.services.search.search(
            SearchQuery(text="congés payés salarié", limit=3)
        )
        assert source_names(results)[0] == "politique-de-conges.md"

    async def test_a_japanese_query_finds_the_japanese_document(
        self, corpus: Harness
    ) -> None:
        results = await corpus.services.search.search(
            SearchQuery(text="四半期会議のメモ", limit=3)
        )
        assert source_names(results)[0] == "会議メモ.txt"

    async def test_a_shared_term_returns_both_documents_that_use_it(
        self, corpus: Harness
    ) -> None:
        # "runbook" appears in the Kubernetes doc and the onboarding checklist.
        results = await corpus.services.search.search(
            SearchQuery(text="deployment runbook", limit=6)
        )
        names = source_names(results)
        assert "kubernetes-runbook.md" in names
        assert "onboarding-checklist.md" in names


class TestSemanticQueries:
    async def test_a_heading_term_matches_its_section(self, corpus: Harness) -> None:
        results = await corpus.services.search.search(
            SearchQuery(text="ingress controller rollout", limit=3)
        )
        assert source_names(results)[0] == "kubernetes-runbook.md"

    async def test_the_matched_chunk_carries_its_heading(self, corpus: Harness) -> None:
        results = await corpus.services.search.search(
            SearchQuery(text="supplier invoice matched against a purchase order")
        )
        assert results
        assert results[0].heading is not None
        assert "Invoice" in results[0].heading


class TestFilteredQueries:
    async def test_an_extension_filter_narrows_the_corpus(
        self, corpus: Harness
    ) -> None:
        results = await corpus.services.search.search(
            SearchQuery(text="notes", extensions=(".txt",), limit=10)
        )
        assert set(source_names(results)) <= {"sourdough-notes.txt", "会議メモ.txt"}

    async def test_a_markdown_filter_excludes_plain_text(self, corpus: Harness) -> None:
        results = await corpus.services.search.search(
            SearchQuery(text="policy", extensions=(".md",), limit=10)
        )
        assert all(name.endswith(".md") for name in source_names(results))

    async def test_a_modified_date_window_selects_the_expected_documents(
        self, corpus: Harness
    ) -> None:
        old = datetime(2020, 1, 1, tzinfo=UTC)
        target = corpus.state.get_source_by_path(
            str(corpus.workspace / "invoice-policy.md")
        )
        assert target is not None
        # Backdate one document and re-index so the search plane agrees.
        aged = replace(target, modified_at=old)
        corpus.state.upsert_source(aged)
        await corpus.index.update_source_metadata(aged)

        recent_only = await corpus.services.search.search(
            SearchQuery(
                text="invoice reconciliation",
                modified_after=old + timedelta(days=1),
                limit=10,
            )
        )
        assert "invoice-policy.md" not in source_names(recent_only)

        aged_only = await corpus.services.search.search(
            SearchQuery(
                text="invoice reconciliation",
                modified_before=old + timedelta(days=1),
                limit=10,
            )
        )
        assert source_names(aged_only) == ["invoice-policy.md"]

    async def test_a_root_filter_scopes_results(self, harness: Harness) -> None:
        first = harness.workspace / "one"
        second = harness.workspace / "two"
        (first).mkdir()
        (second).mkdir()
        (first / "alpha.md").write_text(
            "Shared retrieval term in the first folder.", encoding="utf-8"
        )
        (second / "beta.md").write_text(
            "Shared retrieval term in the second folder.", encoding="utf-8"
        )
        root_one = harness.approve(first)
        harness.approve(second)
        await harness.drain()

        results = await harness.services.search.search(
            SearchQuery(text="shared retrieval term", root_ids=(root_one.root_id,))
        )
        assert source_names(results) == ["alpha.md"]


class TestStability:
    async def test_the_same_query_always_returns_the_same_order(
        self, corpus: Harness
    ) -> None:
        query = SearchQuery(text="deployment runbook rollout", limit=6)
        runs = [
            source_names(await corpus.services.search.search(query)) for _ in range(5)
        ]
        assert all(run == runs[0] for run in runs)

    async def test_reindexing_does_not_change_the_ranking(
        self, corpus: Harness
    ) -> None:
        query = SearchQuery(text="invoice reconciliation", limit=6)
        before = source_names(await corpus.services.search.search(query))

        for root in corpus.state.list_roots():
            await corpus.services.indexing.rebuild_root(root)
        await corpus.drain(rounds=30)

        after = source_names(await corpus.services.search.search(query))
        assert after == before

    async def test_the_limit_prefix_is_stable(self, corpus: Harness) -> None:
        """A smaller limit must return a prefix of the larger result list."""
        wide = source_names(
            await corpus.services.search.search(
                SearchQuery(text="deployment runbook", limit=6)
            )
        )
        narrow = source_names(
            await corpus.services.search.search(
                SearchQuery(text="deployment runbook", limit=2)
            )
        )
        assert wide[: len(narrow)] == narrow


class TestNoOpeningDuringRetrieval:
    async def test_the_whole_regression_run_opens_no_file(
        self, corpus: Harness
    ) -> None:
        for query in ["invoice", "sourdough", "congés", "会議", "runbook"]:
            await corpus.services.search.search(SearchQuery(text=query))
        assert corpus.opener.opened == []


def test_the_corpus_contains_no_personal_data() -> None:
    """Guard against a real document being pasted in during maintenance."""
    joined = " ".join(CORPUS.values()) + " ".join(CORPUS)
    assert "@" not in joined
    assert not any(part.startswith("/Users/") for part in joined.split())
    assert "password" not in joined.lower()
