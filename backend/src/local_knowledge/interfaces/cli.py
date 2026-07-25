"""Local administration commands.

This is an operator surface, not a second API: every command calls the same
application services the REST and MCP interfaces use. Secrets are never printed.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from local_knowledge.adapters.tokenizer.gemma import GemmaTokenCounter
from local_knowledge.adapters.tokenizer.gguf_assets import (
    build_tokenizer_assets,
    locate_ollama_model_blob,
)
from local_knowledge.application.config import RuntimeConfig
from local_knowledge.domain.errors import LocalKnowledgeError
from local_knowledge.domain.models import EMBEDDING_MODEL, SearchQuery, SearchResult
from local_knowledge.interfaces.container import running_services
from local_knowledge.interfaces.http.schemas import (
    RootResponse,
    SearchResultResponse,
    SettingsResponse,
    StatusResponse,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="local-knowledge",
        description="Administer the local knowledge index.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("status", help="Print index and dependency health.")
    commands.add_parser("roots", help="List approved folders.")

    add_root = commands.add_parser(
        "add-root", help="Approve a folder you have explicitly chosen."
    )
    add_root.add_argument("path", type=Path)

    remove_root = commands.add_parser(
        "remove-root", help="Stop watching a folder and delete its derived index."
    )
    remove_root.add_argument("root_id")

    rescan = commands.add_parser("rescan", help="Queue a reconciliation scan.")
    rescan.add_argument("--root-id", default=None)

    search = commands.add_parser("search", help="Search the index from the terminal.")
    search.add_argument("query", nargs="+", help="Words to search for.")
    search.add_argument("-n", "--limit", type=int, default=10)
    search.add_argument(
        "-e",
        "--ext",
        action="append",
        default=None,
        dest="extensions",
        help="Restrict to an extension. Repeatable, e.g. -e .md -e .pdf",
    )
    search.add_argument("--root-id", action="append", default=None, dest="root_ids")
    search.add_argument(
        "--json", action="store_true", help="Emit JSON instead of a readable table."
    )

    open_source = commands.add_parser(
        "open", help="Open an indexed file after revalidating it."
    )
    open_source.add_argument("source_id")

    commands.add_parser("pause", help="Pause indexing.")
    commands.add_parser("resume", help="Resume indexing.")
    commands.add_parser("run-jobs", help="Drain the job queue once and exit.")

    provision = commands.add_parser(
        "provision-tokenizer",
        help="Write embeddinggemma tokenizer assets from the local Ollama model.",
    )
    provision.add_argument(
        "--destination",
        type=Path,
        default=None,
        help="Where to write the assets. Defaults to <state-dir>/tokenizer.",
    )
    provision.add_argument("--model", default=EMBEDDING_MODEL)

    return parser


def _provision_tokenizer(arguments: argparse.Namespace) -> int:
    """Provision tokenizer assets. Deliberately does not build the service graph.

    This command must work before Elasticsearch exists, so it touches nothing but
    the local Ollama blob and the destination directory.
    """
    config = RuntimeConfig.from_environment()
    destination = arguments.destination or (config.state_dir / "tokenizer")
    blob = locate_ollama_model_blob(arguments.model)
    source = build_tokenizer_assets(blob, destination)

    counter = GemmaTokenCounter.from_directory(destination)
    probe = counter.count("The quick brown fox jumps over the lazy dog.")
    _emit(
        {
            "architecture": source.architecture,
            "destination": str(destination),
            "probe_token_count": probe,
            "vocabulary_size": source.vocabulary_size,
        }
    )
    print(
        f"\nSet this so indexing can measure chunk sizes:\n"
        f'  export LOCAL_KNOWLEDGE_TOKENIZER_DIR="{destination}"',
        file=sys.stderr,
    )
    return 0


async def _execute(arguments: argparse.Namespace) -> int:
    config = RuntimeConfig.from_environment()
    # The worker stays off: a short-lived command should not start background
    # loops it will immediately tear down.
    async with running_services(config, start_worker=False) as services:
        match arguments.command:
            case "status":
                snapshot = await services.status.snapshot()
                _emit(StatusResponse.from_domain(snapshot).model_dump(mode="json"))
            case "roots":
                _emit(
                    [
                        RootResponse.from_domain(root).model_dump(mode="json")
                        for root in services.sources.list_roots()
                    ]
                )
            case "add-root":
                root = services.sources.approve_root(arguments.path)
                services.indexing.enqueue_root_scan(root.root_id)
                _emit(RootResponse.from_domain(root).model_dump(mode="json"))
            case "remove-root":
                await services.sources.remove_root(arguments.root_id)
                _emit({"removed": arguments.root_id})
            case "rescan":
                if arguments.root_id is None:
                    jobs = services.indexing.enqueue_all_root_scans()
                else:
                    root = services.indexing.require_root(arguments.root_id)
                    jobs = (services.indexing.enqueue_root_scan(root.root_id),)
                _emit({"queued_jobs": len(jobs)})
            case "pause":
                _emit(
                    SettingsResponse.from_domain(
                        services.sources.pause_indexing()
                    ).model_dump(mode="json")
                )
            case "resume":
                _emit(
                    SettingsResponse.from_domain(
                        services.sources.resume_indexing()
                    ).model_dump(mode="json")
                )
            case "search":
                results = await services.search.search(
                    SearchQuery(
                        text=" ".join(arguments.query),
                        limit=arguments.limit,
                        extensions=tuple(arguments.extensions or ()),
                        root_ids=tuple(arguments.root_ids or ()),
                    )
                )
                if arguments.json:
                    _emit(
                        [
                            SearchResultResponse.from_domain(r).model_dump(mode="json")
                            for r in results
                        ]
                    )
                else:
                    _print_results(results)
            case "open":
                opened = await services.search.open_source(arguments.source_id)
                print(f"Opened {opened.display_name}", file=sys.stderr)
            case "run-jobs":
                processed = 0
                while True:
                    handled = await services.indexing.process_due_jobs()
                    if handled == 0:
                        break
                    processed += handled
                _emit({"processed_jobs": processed})
    return 0


def _print_results(results: Sequence[SearchResult]) -> None:
    """Render hits for a human reading a terminal.

    Scores are shown because they explain the ordering, but they are ranking
    artifacts and not comparable between queries.
    """
    if not results:
        print("No matches. Check `local-knowledge status` for indexed source count.")
        return
    for rank, result in enumerate(results, start=1):
        location = ""
        if result.page_start is not None:
            location = (
                f" p.{result.page_start}"
                if result.page_start == result.page_end
                else f" p.{result.page_start}-{result.page_end}"
            )
        elif result.slide_number is not None:
            location = f" slide {result.slide_number}"

        print(f"{rank:2d}. {result.display_name}{location}")
        print(f"    score {result.fused_score:.4f}   id {result.source_id}")
        if result.heading:
            print(f"    section: {result.heading}")
        print(f"    {result.snippet}")
        print()
    print(f"{len(results)} result(s). Open one with: local-knowledge open <id>")


def _emit(payload: object) -> None:
    json.dump(payload, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")


def main() -> int:
    arguments = build_parser().parse_args()
    try:
        if arguments.command == "provision-tokenizer":
            return _provision_tokenizer(arguments)
        return asyncio.run(_execute(arguments))
    except LocalKnowledgeError as error:
        # Print the curated public message; diagnostics stay in the local log.
        print(f"{error.code}: {error.public_message}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
