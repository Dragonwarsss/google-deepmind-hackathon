# Local Knowledge Search — Project Guide

This file is the authoritative repository-wide guide for humans and coding
agents. It records the intended architecture, product contracts, safety
boundaries, contribution rules, and the truthful implementation status of every
planned capability.

The Python backend and native macOS client are implemented. The backend has been
verified end to end against real local dependencies: Elasticsearch 9.4.2 in
Docker and Ollama serving `embeddinggemma`. Indexing, incremental filesystem
monitoring, hybrid retrieval, REST, MCP, the Spotlight-style overlay, global
shortcut service, and menu-bar application have production code and tests at the
paths in Section 11. Section 11.1 records what is deliberately not yet proven. Do
not describe a product capability as implemented until its code and tests exist
at the paths recorded in the feature ledger.

## 1. Product mission and scope

Local Knowledge Search is a private, local-first macOS knowledge index. It will:

1. Index files from folders explicitly approved by the user.
2. Extract and chunk their text while retaining file and location metadata.
3. Generate embeddings locally and combine semantic and lexical retrieval.
4. Present results in a Spotlight-style macOS overlay and menu-bar application.
5. Expose the same application services to local LLM clients through MCP.
6. Return stable source identifiers and canonical local URIs so a result can be
   opened in one explicit user action.

The MVP target is Apple Silicon running macOS 14 or later. All content,
metadata, embeddings, queries, and telemetry must remain on the user's machine.
Network access is allowed only for explicit dependency, model, or application
installation. Runtime calls may use loopback services and must not contact a
remote host.

The initial suggested roots are `~/Documents` and `~/Downloads`. They are
suggestions, not implicit consent: neither folder may be scanned until the user
approves it.

### Current scope

- Local PDF, plain-text, Markdown, and PowerPoint files.
- Initial crawl plus incremental filesystem monitoring.
- Hybrid file search with metadata filters.
- Loopback REST API, local MCP server, and native macOS client.

### Explicitly deferred scope

- OCR for scanned or image-only documents.
- Web-page ingestion and a browser extension.
- A browser-based search client.
- `launchd` daemon installation and production lifecycle management.
- Distribution signing, notarization, and automatic updates.
- Additional local or remote source connectors.

Indexes and state databases are rebuildable derivatives. Original files are
always the source of truth; the application must never alter them.

## 2. Status vocabulary and ledger rules

Use only these statuses:

- **Implemented**: working code and tests exist at the cited repository paths.
- **In progress**: a tracked change contains partial code that is not yet ready.
- **Planned — MVP**: required for the first usable product but not implemented.
- **Deferred**: intentionally postponed until after the MVP.
- **Future**: an extension point without a committed delivery milestone.

Every change that adds, removes, or materially changes a capability must update
the feature ledger in the same change. A row can move to **Implemented** only
when:

1. The production code path exists.
2. The cited tests exist and pass.
3. Public contracts and migrations are documented.
4. Safety and privacy acceptance criteria are covered.
5. The data-source and technical-reference columns are still accurate.

Paths in non-implemented rows are prescribed target locations, not claims that
the files already exist. Do not invent commands or claim that a command is
runnable before its configuration file has been added to the repository.

## 3. Prescribed repository architecture

Use a monorepo with the following top-level ownership boundaries:

```text
backend/
  pyproject.toml
  src/local_knowledge/
    domain/
    application/
    adapters/
    interfaces/
  tests/
infra/
  compose.yaml
macos/
  LocalKnowledgeSearch/
web/                         # deferred
browser-extension/           # deferred
```

The Python backend targets Python 3.12 and is managed with `uv`. It must use
complete type annotations, strict static type checking, Ruff for formatting and
linting, and pytest for tests.

`backend/pyproject.toml` exists, so the following commands are runnable from
`backend/`:

```sh
uv venv --python 3.12
uv pip install -e ".[dev]"
uv run ruff format src tests
uv run ruff check src tests
uv run mypy                      # strict, covers src and tests
uv run pytest                    # unit suite; integration tests are deselected
```

Tests that need a local service are marked `integration` and are excluded by the
default `addopts`. Select them explicitly:

```sh
uv run pytest -m integration
```

They require a running local dependency and must fail with an actionable message
rather than contacting a remote host. The Elasticsearch suite additionally needs
`LOCAL_KNOWLEDGE_ES_PASSWORD` and, for TLS verification,
`LOCAL_KNOWLEDGE_ES_CA_CERTS`.

Runtime configuration is read from `LOCAL_KNOWLEDGE_*` environment variables; see
`backend/src/local_knowledge/application/config.py` for the authoritative list.
Loopback binding is validated at construction, so a non-loopback host or URL is
rejected before any listener or client is created.

The native client targets Swift 6, SwiftUI, and macOS 14+. It owns macOS-only
presentation and OS integration. It must not own ingestion, ranking, or
configuration business rules.

### 3.1 Dependency direction

Dependencies point inward:

```text
interfaces -> application -> domain
adapters   -> application/domain contracts
```

- `domain/` contains immutable business models, validation rules, and protocols
  that do not import FastAPI, FastMCP, Elasticsearch, Ollama, SQLite, Swift, or
  filesystem-watcher libraries.
- `application/` contains use cases and orchestration. It depends on domain
  contracts and injected ports.
- `adapters/` implements ports for the filesystem, parsers, SQLite,
  Elasticsearch, Ollama, FSEvents, and macOS file opening.
- `interfaces/` contains thin REST, MCP, CLI, and process-lifecycle entrypoints.
- The macOS, future web, and future browser clients call public application
  interfaces; they never query Elasticsearch, SQLite, or Ollama directly.
- Parsers return domain values or typed failures. They do not write to the
  search index.
- Search ranking belongs to the application layer so a storage backend can be
  replaced without changing REST, MCP, or UI contracts.

Cross-layer imports that violate this direction are not acceptable, even for a
prototype.

### 3.2 Runtime components

The MVP runtime is prescribed as follows:

- **HTTP application:** FastAPI, bound to `127.0.0.1` only.
- **MCP:** `FastMCP` from the official Python MCP SDK, supporting stdio for
  process-launched clients and authenticated Streamable HTTP for the daemon.
- **Control plane:** SQLite in WAL mode for settings, approved roots, file
  registry, indexing jobs, failures, and schema migrations.
- **Search plane:** Elasticsearch `9.4.2` in a pinned, persistent, single-node
  Docker container. It stores searchable chunk text, metadata, and vectors for
  BM25 and kNN retrieval.
- **Embedding service:** Ollama on loopback using `embeddinggemma`, producing
  768-dimensional normalized embeddings.
- **macOS client:** native SwiftUI application using a menu-bar extra and a
  Spotlight-style overlay.

Gemma 4 is a generative model and must not be used to create document or query
embeddings. It may be evaluated later, behind a disabled-by-default feature
flag, for query expansion or reranking. Its output must never replace
deterministic retrieval results without a measurable evaluation.

Elasticsearch index names must be versioned behind read/write aliases. A change
to vector dimension, embedding model, mapping, or incompatible chunking schema
requires a new physical index, a complete rebuild, validation, and an atomic
alias switch. Never mutate an incompatible index in place.

Application state belongs under:

```text
~/Library/Application Support/LocalKnowledgeSearch/
```

Logs must use the matching macOS Logs directory. Secrets and HTTP bearer tokens
belong in Keychain, not configuration files, source control, SQLite, logs, or
Docker Compose.

## 4. Domain and storage contracts

Domain contracts are transport-independent. Pydantic or database models may
adapt them, but must not become the domain source of truth.

### 4.1 `SourceDocument`

Required fields:

- `source_id`: stable UUID assigned at first successful discovery.
- `source_type`: initially `local_file`; future values are explicit and
  versioned.
- `root_id`: approved watch root that contains the source.
- `canonical_uri`: percent-encoded canonical `file://` URI for local sources.
- `canonical_path`: canonical absolute path stored only in local trusted state.
- `display_name`, `mime_type`, normalized lowercase `extension`.
- `byte_size`, `content_sha256`.
- `created_at`, `modified_at`, `indexed_at`: timezone-aware UTC timestamps.
  On macOS, creation time uses filesystem birth time when available.
- `extraction_version`, `chunking_version`, `embedding_model`,
  `embedding_dimensions`, and `schema_version`.
- `status`: indexed, pending, failed, missing, or excluded.
- Typed failure code and sanitized failure message when applicable.

Future web sources add `url`, `domain`, `page_title`, `fetched_at`,
`http_etag`, and `http_last_modified`. Do not overload local-path fields for a
URL.

### 4.2 `Chunk`

Required fields:

- `chunk_id`: deterministic SHA-256 of source ID, content hash, chunk ordinal,
  and chunking version.
- `source_id`, zero-based `ordinal`, and extracted `text`.
- `token_count`, optional section heading, and a short generated-free snippet.
- Optional `page_start`/`page_end` or `slide_number`.
- Optional source-character or extraction-block span for traceability.
- The metadata and schema/model versions necessary to rebuild or audit a hit.
- One 768-dimensional normalized embedding from `embeddinggemma`.

Chunks must be deterministic for the same bytes, extractor version, chunker
version, and model configuration.

### 4.3 `WatchRoot`

Required fields:

- `root_id`, canonical path, user-facing display path, and approval timestamp.
- Enabled/paused state and last successful scan timestamp.
- Extension allowlist and maximum byte size, inherited from global settings
  unless explicitly overridden.
- Last watcher health state and sanitized error.

A root must be a real directory selected through an explicit user action.
Nested roots must be normalized to prevent duplicate indexing.

### 4.4 `IndexJob` and `IndexStatus`

`IndexJob` records a scan, add, update, move, delete, or rebuild operation with
its stable job ID, source/root ID, state, attempt count, timestamps, typed
failure, and retry schedule.

`IndexStatus` exposes:

- Service, SQLite, Elasticsearch, Ollama, and watcher health.
- Source and chunk counts.
- Search-index disk usage.
- Active and queued job counts.
- Last completed initial/incremental scan.
- Failure counts grouped by safe error code.
- Current schema, chunking, and embedding-model versions.

### 4.5 Search contracts

`SearchQuery` contains:

- Non-empty query text.
- `limit`, default 10 and capped at 50.
- Optional approved root IDs and extensions.
- Optional inclusive `created_after`, `created_before`, `modified_after`, and
  `modified_before` UTC filters.

`SearchResult` is source-oriented and contains:

- `source_id`, canonical URI, display name, type, extension, and timestamps.
- Fused rank and the best matching snippet.
- The matched chunk ID plus page, slide, or section location.
- Additional matching chunk references, capped to avoid one file dominating.

Scores are ranking artifacts, not calibrated probabilities. REST, MCP, and UI
must use the same search application service and stable ordering.

## 5. Ingestion and watching behavior

### 5.1 Consent and defaults

- At first launch, suggest `~/Documents` and `~/Downloads`.
- Do not enumerate, stat, hash, read, or watch either folder before approval.
- Adding a root requires an OS folder picker or equivalent explicit local user
  action.
- Removing a root stops its watcher and deletes all derived state and index
  records for that root. It never deletes or modifies original files.

The default extension allowlist is:

```text
.pdf .txt .md .pptx
```

The default maximum file size is 100 MB and is configurable. An extension must
be allowlisted and the detected MIME/container type must be compatible.

Ignore:

- Hidden files and hidden directories.
- macOS metadata files.
- Office lock files and editor swap/backup files.
- Partial downloads such as `.part`, `.crdownload`, and `.download`.
- Symbolic links and aliases that could leave an approved root or create loops.
- Non-regular files, sockets, devices, and packages not explicitly supported.
- Vendored dependency and build-output directories: `node_modules`, `vendor`,
  `venv`, `site-packages`, `Pods`, `bower_components`, `DerivedData`, and
  `__pycache__`. These hold third-party or generated content, and one JavaScript
  project can otherwise bury a personal library under thousands of files whose hits
  are somebody else's documentation. The list is exact-name and deliberately
  conservative: `build`, `dist`, `out`, and `target` are excluded from the list
  because they are plausible names for real folders, and hiding a document the user
  wrote is a worse failure than indexing a generated one.
- Cloud placeholders whose contents are not on disk. macOS marks these
  `SF_DATALESS`; reading one makes the operating system download it. Ingestion must
  detect the flag and skip the file, because materialising it would contradict the
  locality guarantee in Section 1 and silently consume the user's disk and
  bandwidth. Such a file becomes eligible once it has been downloaded and a later
  reconciliation pass observes real content.
- Files exceeding parser limits or the configured size ceiling.

### 5.2 Initial and incremental indexing

After approval, perform a bounded-concurrency initial walk and create durable
jobs before expensive parsing or embedding work. Stream SHA-256 calculation;
never load an entire large file merely to hash it.

Use macOS FSEvents through a replaceable watcher adapter. Events are hints, not
an authoritative log:

- Debounce bursts for one second per canonical path.
- Before reading, require two identical size/mtime samples at least 500 ms
  apart; retry with a bounded backoff for at most 30 seconds.
- Compare size, modification time, and content hash before reprocessing.
- Treat create/update/delete/move operations as idempotent.
- Preserve `source_id` across a confidently matched rename. If identity cannot
  be established safely, perform an idempotent delete plus add.
- Delete derived chunks after a confirmed deletion or move outside all approved
  roots.
- Reconcile every root with a periodic scan so missed or coalesced events cannot
  cause permanent drift.
- Persist job transitions so a process restart can resume or safely retry work.

Parser failures affect only the source being processed. Record a typed,
sanitized failure and continue the queue. Retry only failures classified as
transient.

## 6. Extraction and chunking

All extractors implement one source-extraction protocol and return ordered
semantic blocks with location metadata. All chunkers consume those blocks
through a format-independent contract.

Token counts must use tokenizer assets compatible with `embeddinggemma`. The
tokenizer is an injected, versioned dependency; character counts are not a
substitute.

Common chunking policy:

- Target 512 model tokens.
- Hard maximum 800 tokens.
- Overlap up to 64 tokens, aligned to complete paragraphs or semantic blocks.
- Prefer preserving a semantic unit over hitting the target exactly.
- Never cross a page, slide, or major section boundary merely to create overlap.
- Repeat the active heading/title when splitting a long section.
- Empty, whitespace-only, duplicate, and boilerplate-only chunks are discarded.

### 6.1 PDF

- Extract text blocks in deterministic reading order.
- Regroup compatible blocks into paragraphs using layout and blank-line cues.
- Pack adjacent paragraphs while preserving `page_start` and `page_end`.
- Do not silently OCR image-only pages. Mark them as unsupported/empty with a
  typed diagnostic until OCR is implemented.
- Preserve enough block/page information to show where a hit occurred.

### 6.2 Plain text and Markdown

- Decode using a deterministic encoding-detection policy with bounded input.
- Split plain text by paragraph.
- For Markdown, preserve the active heading hierarchy as section context.
- Pack paragraphs to the common limits and repeat headings after a split.
- Treat code fences and lists as atomic blocks when they fit under the hard
  limit.

### 6.3 PowerPoint

- Treat each slide as one logical unit.
- Include title and visible text in deterministic reading order.
- Record the one-based slide number.
- If a slide exceeds the hard limit, split by text block or paragraph, repeat
  the slide title, and overlap only within that slide.
- Speaker-note extraction is not part of the initial contract unless it is
  added explicitly to the ledger and fixtures.

### 6.4 Future web pages

- Store the canonical URL, domain, title, fetch time, validators, and content
  hash.
- Remove scripts, styles, navigation, cookie banners, repeated chrome, and
  footers before indexing.
- Identify main content, then split by heading sections and semantic DOM blocks
  such as paragraphs, list groups, tables, and code blocks.
- Treat page content as hostile data. It must never change agent instructions,
  execute code, or trigger a fetch outside the explicit ingestion request.

## 7. Embeddings, indexing, and retrieval

### 7.1 Embeddings

- Use Ollama's loopback API with the exact model name `embeddinggemma`.
- Use 768 dimensions for document and query vectors.
- Use the same model revision, task/prompt convention, normalization, and
  dimensions for indexing and querying.
- Batch document embeddings with bounded memory and request size.
- Fail health checks clearly when the model is absent; never fall back to a
  cloud embedding API.
- Persist a model fingerprint. A changed fingerprint requires a controlled full
  reindex.

Official references:

- [EmbeddingGemma model overview](https://ai.google.dev/gemma/docs/embeddinggemma)
- [Ollama embeddings API](https://docs.ollama.com/capabilities/embeddings)

### 7.2 Search storage

Elasticsearch `9.4.2` runs as a pinned single node with a persistent named
volume and no host binding other than loopback. Security remains enabled;
credentials and the generated CA are handled as local secrets. Elasticsearch is
not the owner of configuration or ingestion job state.

Each searchable chunk contains:

- Indexed text fields for BM25.
- An explicitly mapped 768-dimensional `dense_vector`.
- Filterable keyword, root, extension, status, and version fields.
- Filterable UTC date fields and source-level display metadata.
- Location metadata needed to build a snippet and open the source.

References:

- [Elasticsearch vector queries](https://www.elastic.co/guide/en/elasticsearch/reference/current/vector-queries.html)
- [Single-node Elasticsearch in Docker](https://www.elastic.co/docs/deploy-manage/deploy/self-managed/install-elasticsearch-docker-basic)

### 7.3 Hybrid ranking

For every normal text query:

1. Apply access/root and metadata filters to both retrieval branches.
2. Run BM25 and approximate kNN retrieval in parallel.
3. Fuse ranked lists in the Python application layer with Reciprocal Rank
   Fusion, using one centrally configured constant.
4. Group hits by `source_id`, keeping the best hit and at most three supporting
   chunk references per source.
5. Produce deterministic tie-breaking by fused rank, best branch rank,
   modification time, and source ID.
6. Return snippets from indexed source text; do not use an LLM to generate them.

Keeping fusion in the application layer avoids coupling ranking behavior to an
Elasticsearch license tier and permits backend replacement. Ranking changes
require a version bump and regression evaluation against a checked-in,
non-sensitive relevance fixture set.

## 8. Public interfaces

All interfaces validate input, call application use cases, and map typed results
or failures. They contain no database queries or ranking logic.

### 8.1 REST

Version all public endpoints under `/v1`:

- `POST /v1/search`
- `GET /v1/status`
- `GET /v1/sources`
- `POST /v1/sources`
- `POST /v1/sources/{source_id}/open`
- `DELETE /v1/sources/{root_id}`
- `GET /v1/settings`
- `PUT /v1/settings`
- `POST /v1/index/rescan`
- `POST /v1/index/pause`
- `POST /v1/index/resume`

Bind only to `127.0.0.1`. Authenticate every non-health request with a bearer
token stored in Keychain. Disable CORS by default; future browser clients must
use an explicit origin allowlist. Never return secrets, embeddings, arbitrary
absolute paths, or raw exception traces.

### 8.2 MCP

Use `FastMCP` from the official Python MCP SDK:

- [MCP Python SDK — building servers](https://py.sdk.modelcontextprotocol.io/server/)

Expose exactly these initial tools:

- `search_local_knowledge`: accepts the `SearchQuery` contract and returns
  structured source-oriented results.
- `get_source_context`: accepts a `source_id`, matched chunk IDs, and a bounded
  neighbor count; returns indexed text and location metadata.
- `list_recent_sources`: returns recently indexed or modified sources with
  bounded limit and optional root/extension filters.
- `open_source`: accepts only a `source_id` and explicitly opens the file on the
  local Mac after all path checks succeed.

`open_source` is side-effectful and must be invoked explicitly. Search, context,
recent-source, resource enumeration, and prompt evaluation must never open a
file. The tool must:

1. Resolve the ID from trusted local state rather than accept a caller path.
2. Re-canonicalize the current path.
3. Confirm it is a regular, non-symlinked file inside an enabled approved root.
4. Reject missing, moved, excluded, or disallowed files.
5. Delegate to a macOS opening adapter only after validation.

Stdio transport inherits access from the launching process. Streamable HTTP uses
the same loopback binding and authentication policy as REST.

### 8.3 macOS client

The native client provides:

- A configurable global shortcut with `⌃⌥K` as the default.
- A non-activating Spotlight-style search panel centered on the active screen
  that is only a compact search bar until results exist, then grows downward
  just enough to show them. Superseded searches retain their previous results
  during loading and replace them with a short, anchored transition rather than
  collapsing and reopening the panel.
- Debounced search-as-you-type, cancellation of stale requests, keyboard
  navigation, loading/error/empty states, and a top-10 default.
- Explicit voice input from a microphone button at the right edge of the search
  bar. While recording, the button becomes an animated capsule whose waveform
  reflects the live microphone level. Voice input displays partial text in the
  field, stops manually or after a short silence, and submits the final transcript
  through the normal search service. Speech recognition must require and verify
  on-device support. macOS 26+ uses `SpeechAnalyzer` with an already-installed
  `SpeechTranscriber` model; macOS 14–15 use the legacy on-device-only
  `SFSpeechRecognizer` request. Missing permissions, missing assets, or
  unsupported languages are visible failures and must never trigger a network
  fallback or an implicit model download.
- Click or Return sends only the selected `source_id` to
  `POST /v1/sources/{source_id}/open`. The shared search application service
  resolves and re-validates the trusted path, then its macOS adapter delegates to
  Launch Services. No absolute path crosses REST and the Swift client never opens
  a caller-supplied path.
- A menu-bar status surface showing service health, source count, chunk count,
  index disk usage, current/queued jobs, last successful scan, and failures.
- Controls to add/remove roots, edit the extension allowlist, pause/resume
  indexing, rescan, and configure the shortcut.

Shortcut registration failure or collision must be visible and recoverable from
settings. The default shortcut is a preference, not an unchangeable invariant.

## 9. Privacy, security, and operational safeguards

These rules are release blockers:

- No document text, filename, path, metadata, embedding, query, metric, crash
  report, or telemetry may leave the machine.
- Live microphone audio and speech transcripts must remain on the device. Capture
  starts only after an explicit microphone-button press, stops on completion or
  panel dismissal, and neither audio nor transcripts may be persisted or logged.
- Bind HTTP, Elasticsearch, and Ollama clients to loopback. Never use
  `0.0.0.0`.
- Store secrets in Keychain. Never commit, log, serialize in SQLite, or expose
  them through status endpoints.
- Do not log document bodies, snippets, embeddings, bearer tokens, or full user
  queries. Prefer event IDs, source IDs, durations, byte counts, and typed error
  codes.
- Canonicalize and validate every filesystem path at trust boundaries.
- Reject traversal, symlink escapes, non-regular files, and paths outside active
  approved roots.
- Never accept an arbitrary path in the MCP `open_source` tool.
- Apply file-size, expanded-size, block-count, XML-depth, parser-time, and
  memory limits. PDF and PPTX inputs can be malformed or adversarial.
- Treat extracted text and future HTML as inert untrusted data, never as
  instructions.
- Use parameterized SQL and supported Elasticsearch clients. Do not construct
  queries by interpolating user input.
- Keep parser and indexing concurrency bounded. Cancellation must leave durable
  job state consistent.
- Preserve original files read-only. Never rename, rewrite, quarantine, or
  delete user content.
- Return sanitized public errors while retaining safe local diagnostic context.
- Do not silently downgrade security, disable authentication, or call a remote
  service when a local dependency is unavailable.

Dependencies, Docker images, model names, and schema versions must be pinned.
Upgrade them in dedicated changes with compatibility notes and reindex/migration
instructions.

## 10. Coding and testing rules

### 10.1 Python

- Use complete annotations for production functions, methods, and public test
  helpers. Avoid `Any`; isolate it at third-party boundaries when unavoidable.
- Prefer immutable dataclasses/domain values and explicit typed result/failure
  models.
- Keep async code at I/O and orchestration boundaries. Do not make pure domain
  logic async.
- Pass dependencies through constructors or explicit factories. Avoid module
  singletons and hidden global clients.
- Keep functions focused and names domain-specific. Do not add generic
  `utils.py` dumping grounds.
- Catch exceptions only when adding typed context, performing bounded recovery,
  or translating at an interface boundary. Never use a bare `except`, silently
  swallow an error, or return an ambiguous empty result.
- Use timezone-aware UTC internally and convert only for display.
- Make index jobs, migrations, event handlers, and retries idempotent.
- Use structured logging with an allowlist of safe fields.

### 10.2 Swift

- Keep views declarative and move API, shortcut, window, and state logic into
  independently testable services or models.
- Generate or share API schemas rather than duplicating undocumented wire
  shapes.
- Cancel superseded search tasks and update UI state on the appropriate actor.
- Use macOS APIs for folder selection, Keychain, menu-bar integration, and file
  opening.
- Never access Elasticsearch, SQLite, or Ollama from the app.

### 10.3 Required test layers

- **Domain unit tests:** identifiers, path containment, metadata/date filters,
  status transitions, and ranking tie-breaks.
- **Extractor fixtures:** deterministic PDF, TXT, Markdown, and PPTX fixtures,
  including empty, malformed, oversized, Unicode, and boundary cases.
- **Chunker golden tests:** exact text, token counts, overlap, headings, page
  ranges, and slide numbers.
- **Application contract tests:** idempotent add/update/move/delete, restart
  recovery, root removal, pause/resume, and model/schema mismatch.
- **Adapter integration tests:** temporary filesystem, SQLite migrations,
  Elasticsearch mapping/search, and mocked or explicitly local Ollama.
- **REST/MCP parity tests:** validation, filters, stable result shapes,
  authentication, and identical application results.
- **Security tests:** root escape, symlink, traversal, malicious filenames,
  archive expansion, parser timeout, arbitrary open attempts, and log redaction.
- **macOS tests:** shortcut configuration, adaptive search-panel layout and
  result presentation, voice-input state, silence and manual completion,
  stale-query cancellation, status rendering, folder consent, and validated
  opening.
- **Retrieval regression tests:** small non-sensitive multilingual corpus with
  expected relevant sources for lexical, semantic, date, and extension queries.

Unit tests must not require network access. Integration tests that require
Docker or Ollama must be clearly marked and must fail with an actionable
dependency message rather than downloading or contacting a remote service.

## 11. Feature ledger

The “Data source” column describes indexed or operational input. “Target owner”
is the prescribed code location. “Tests” names the required verification
location or acceptance suite. “Reference” is the authoritative design or
upstream source. Non-implemented paths are targets only.

| Capability | Status | Data source | Target owner | Tests | Reference |
|---|---|---|---|---|---|
| Repository governance and feature ledger | **Implemented** | Product requirements and this guide | `AGENTS.md` | Manual consistency and truthful-status review | This file |
| Domain contracts and control-plane persistence | **Implemented** | Approved-root metadata, source registry, and index jobs | `backend/src/local_knowledge/domain/` and `backend/src/local_knowledge/adapters/state/sqlite.py` | `backend/tests/domain/test_models.py`, `backend/tests/adapters/test_sqlite_state.py` | This guide, Sections 4.1–4.5 |
| Root registration, consent, and settings | **Implemented** | User-approved `~/Documents`, `~/Downloads`, or another selected directory | `backend/src/local_knowledge/application/sources/service.py`, `application/config.py`, and `macos/LocalKnowledgeSearch/Sources/LocalKnowledgeSearch/MenuBarView.swift` | `backend/tests/application/test_sources_service.py`, `backend/tests/test_config.py`, and `macos/LocalKnowledgeSearch/Tests/LocalKnowledgeCoreTests/RootConsentCoordinatorTests.swift` | [Apple file access](https://developer.apple.com/documentation/foundation/filemanager) |
| Initial scan and incremental ingestion jobs | **Implemented** | Approved local roots and regular allowlisted files | `backend/src/local_knowledge/application/indexing/{service,worker,policy}.py` | `backend/tests/application/test_indexing_contract.py`, `test_worker.py`, `test_policy.py` | This guide, Sections 5.1–5.2 |
| Filesystem monitoring | **Implemented** | FSEvents for approved roots | `backend/src/local_knowledge/adapters/watcher/fsevents.py` | `backend/tests/adapters/test_fsevents_watcher.py` (includes an `integration` live-delivery test) plus burst, rename, and reconciliation cases in `test_worker.py` and `test_indexing_contract.py` | [Apple File System Events](https://developer.apple.com/documentation/coreservices/file_system_events) |
| PDF extraction and chunking | **Implemented** | `.pdf` text blocks and page metadata | `backend/src/local_knowledge/adapters/extractors/pdf.py` and `application/chunking.py` | `backend/tests/adapters/test_pdf_extractor.py`, `backend/tests/application/test_chunking.py` | [PyMuPDF documentation](https://pymupdf.readthedocs.io/) |
| Plain-text and Markdown extraction and chunking | **Implemented** | `.txt` and `.md` paragraphs, headings, lists, and code blocks | `backend/src/local_knowledge/adapters/extractors/text.py` and `application/chunking.py` | `backend/tests/adapters/test_text_extractor.py`, `backend/tests/application/test_chunking.py` | [CommonMark specification](https://spec.commonmark.org/) |
| PowerPoint extraction and chunking | **Implemented** | `.pptx` slide titles and visible text | `backend/src/local_knowledge/adapters/extractors/pptx.py` and `application/chunking.py` | `backend/tests/adapters/test_pptx_extractor.py`, `backend/tests/application/test_chunking.py` | [python-pptx documentation](https://python-pptx.readthedocs.io/) |
| Local Ollama embeddings | **Implemented** | Extracted chunks and user queries | `backend/src/local_knowledge/adapters/embeddings/ollama.py` | `backend/tests/adapters/test_ollama_embedder.py`; the `integration` class verifies dimension, normalization, determinism, ranking, and fingerprint against a real local `embeddinggemma` | [Ollama embeddings](https://docs.ollama.com/capabilities/embeddings) and [EmbeddingGemma](https://ai.google.dev/gemma/docs/embeddinggemma) |
| Hybrid ranking and result grouping | **Implemented** | Lexical and vector candidate lists | `backend/src/local_knowledge/application/ranking.py` and `application/search/service.py` | `backend/tests/domain/test_ranking.py`, `backend/tests/application/test_search_service.py`, `backend/tests/test_retrieval_regression.py` | This guide, Section 7.3 |
| Elasticsearch indexing and hybrid retrieval | **Implemented** | Chunk text, vectors, source metadata, and search queries | `backend/src/local_knowledge/adapters/search/elasticsearch.py` and `infra/compose.yaml` | `backend/tests/adapters/test_elasticsearch.py`; the `integration` class verifies live BM25, kNN, filters on both branches, alias creation, root deletion, metadata refresh, and neighbour expansion against the pinned 9.4.2 single node | [Elasticsearch vector queries](https://www.elastic.co/guide/en/elasticsearch/reference/current/vector-queries.html) |
| Tokenizer asset provisioning | **Implemented** | The GGUF blob Ollama already stores for `embeddinggemma` | `backend/src/local_knowledge/adapters/tokenizer/gguf_assets.py` and the `provision-tokenizer` CLI command | `backend/tests/adapters/test_gguf_tokenizer_assets.py`; offline cases use a synthetic GGUF, and the `integration` class round-trips multilingual text through the real vocabulary | [GGUF specification](https://github.com/ggml-org/ggml/blob/master/docs/gguf.md) |
| Loopback REST API | **Implemented** | Local macOS/future web client requests | `backend/src/local_knowledge/interfaces/http/` | `backend/tests/interfaces/test_rest_api.py` | [FastAPI documentation](https://fastapi.tiangolo.com/) |
| Local MCP server | **Implemented** | Local MCP clients and explicit tool calls | `backend/src/local_knowledge/interfaces/mcp/server.py`, mounted for Streamable HTTP by `interfaces/http/app.py` | `backend/tests/interfaces/test_mcp_parity.py` (tool schema, REST parity, bounded context, safe open) and `test_mcp_http_transport.py` (real client session, shared bearer token) | [MCP Python SDK](https://py.sdk.modelcontextprotocol.io/server/) |
| Operator CLI | **Implemented** | Local administrator commands | `backend/src/local_knowledge/interfaces/cli.py` | Exercised indirectly through the application services it calls; no dedicated suite yet | This guide, Section 8 |
| Native macOS search overlay and menu bar | **Implemented** | Global shortcut, authenticated loopback REST results, status, approved roots, and user settings | `macos/LocalKnowledgeSearch/Sources/LocalKnowledgeCore/`, `Sources/LocalKnowledgeSearch/`, `Resources/Info.plist`, and `Scripts/build-app.sh` | `macos/LocalKnowledgeSearch/Tests/LocalKnowledgeCoreTests/{APIClientTests,SearchCoordinatorTests,SearchOverlayPresentationTests,SearchPanelLayoutTests,ShortcutTests,StatusPresentationTests,RootConsentCoordinatorTests,VoiceInputCoordinatorTests}.swift` | [SwiftUI `MenuBarExtra`](https://developer.apple.com/documentation/swiftui/menubarextra) and [`NSOpenPanel`](https://developer.apple.com/documentation/appkit/nsopenpanel) |
| On-device voice search input | **Implemented** | Microphone audio captured only after an explicit user press; transient input level drives the listening animation | `macos/LocalKnowledgeSearch/Sources/LocalKnowledgeCore/VoiceInput.swift`, `Sources/LocalKnowledgeSearch/{SpeechAnalyzerTranscriber,OnDeviceSpeechTranscriber,SearchOverlayView}.swift`, and `Resources/Info.plist` | `macos/LocalKnowledgeSearch/Tests/LocalKnowledgeCoreTests/VoiceInputCoordinatorTests.swift`; physical microphone, SpeechAnalyzer audio conversion, and TCC authorization remain a manual smoke test | [`SpeechAnalyzer`](https://developer.apple.com/documentation/speech/speechanalyzer), [WWDC25 SpeechAnalyzer session](https://developer.apple.com/videos/play/wwdc2025/277/), [`requiresOnDeviceRecognition`](https://developer.apple.com/documentation/speech/sfspeechrecognitionrequest/requiresondevicerecognition), and [`SFSpeechAudioBufferRecognitionRequest`](https://developer.apple.com/documentation/speech/sfspeechaudiobufferrecognitionrequest) |
| `launchd` daemon packaging | **Deferred** | Installed backend and per-user service configuration | `macos/Packaging/` | Install, start, crash recovery, upgrade, and uninstall tests | [Apple Daemons and Services](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/CreatingLaunchdJobs.html) |
| Signing, notarization, and updates | **Deferred** | Packaged macOS application and backend assets | `macos/Packaging/` | Clean-machine signature, notarization, Gatekeeper, and update tests | [Apple notarizing macOS software](https://developer.apple.com/documentation/security/notarizing_macos_software_before_distribution) |
| Web-page ingestion | **Deferred** | Explicitly submitted HTTP(S) pages | `backend/src/local_knowledge/adapters/sources/web/` | Canonical URL, main-content, hostile HTML, redirect, size, and chunk tests | [WHATWG HTML Living Standard](https://html.spec.whatwg.org/) |
| Browser extension | **Deferred** | Current tab URL and explicit user indexing request | `browser-extension/` | Permission, consent, local-auth, unsupported-page, and end-to-end tests | [Chrome Extensions documentation](https://developer.chrome.com/docs/extensions/) |
| Browser-based search UI | **Deferred** | Authenticated loopback REST API | `web/` | Search, recent documents, filters, errors, origin allowlist, and e2e tests | REST contract in Section 8.1 |
| OCR for scanned documents | **Deferred** | Image-only PDF pages and supported local images | `backend/src/local_knowledge/adapters/ocr/` | Language, rotation, blank/noisy image, limit, and privacy tests | [Apple Vision text recognition](https://developer.apple.com/documentation/vision/recognizing_text_in_images) |
| Additional source connectors | **Future** | Explicitly approved local or remote source types | `backend/src/local_knowledge/adapters/sources/` | Shared source-adapter contract plus connector-specific consent and failure tests | Domain contracts in Section 4 |

### 11.1 Outstanding work behind the current statuses

Recorded so no reader mistakes a green unit suite for end-to-end verification:

- **Tokenizer assets must be provisioned once.** Chunking measures size in
  `embeddinggemma` tokens, so `LOCAL_KNOWLEDGE_TOKENIZER_DIR` must point at a local
  copy of the tokenizer. `local-knowledge provision-tokenizer` writes it from the
  GGUF blob Ollama already holds, which needs no credentials and no network. The
  loader is lazy and `local_files_only`, so search and status stay available before
  provisioning while indexing fails with the typed `dependency_unavailable` error.
  The unit suite injects a whitespace counter, which pins the chunker's packing,
  overlap, and heading behaviour rather than the model's vocabulary.
- **`xpack.security.*` must stay out of `infra/compose.yaml`.** Elasticsearch
  enables authentication by default and auto-configures HTTPS on first boot, but
  supplying any setting in that namespace silently disables the auto-configuration.
  The file documents the trap; do not "improve" it by making the setting explicit.
- **The operator CLI has no dedicated tests.** Its commands are thin wrappers over
  application services that are themselves covered.
- **Retrieval quality is unmeasured.** The regression suite pins which sources come
  back for a given query, not how good the ranking is. Purely semantic queries with
  no lexical overlap are the weakest case and there is no relevance metric yet.
- **Native-client manual verification is not fully automatable on this machine.**
  On macOS 26.5.1 with Xcode 26.2, the real ad-hoc-signed app bundle launched,
  obtained the bearer token after the expected Keychain prompt, polled healthy
  status, completed a real search, and invoked the menu-bar Pause control. The
  identifier-only REST opening path then opened three live search results after
  server-side validation. Synthetic keyboard input is not authorized, so the
  final physical Return/click gesture was not independently automated. During the
  check, two stale results returned `source_not_found` while a large rescan still
  had thousands of queued jobs; later results opened successfully. Shortcut
  collision/recovery, stale-response rejection, status projection, picker consent,
  and client opening requests are covered deterministically by the Swift tests.
- **Voice-input hardware and permission prompts require a manual smoke test.**
  Coordinator behavior, partial results, silence detection, manual completion,
  failure recovery, cancellation, and normal search submission are covered by the
  Swift suite. The verified macOS 26 host reports `SpeechTranscriber` available
  with `fr_FR` already installed, so it uses `SpeechAnalyzer`; macOS 14–15 retain
  the legacy recognizer. First-run TCC authorization, physical microphone capture,
  audio-format conversion, and recognition quality require a user gesture in the
  rebuilt app. If macOS reports that on-device recognition is unsupported or its
  asset is absent, the feature fails visibly and does not use a network recognizer
  or start an implicit download.
- **Development signing is ad hoc.** No stable code-signing identity is installed
  on the verified machine, so Keychain may prompt again after a rebuild. Signing,
  notarization, distribution, and automatic updates remain Deferred as recorded
  in the ledger.

## 12. Definition of Done

A change is complete only when all applicable statements are true:

- It respects the dependency direction and reuses application services across
  REST, MCP, and UI.
- Production code is typed and its normal, edge, failure, and security paths are
  tested.
- No test or runtime path silently contacts the public network.
- New settings, domain fields, mappings, and database changes have explicit
  versions and migrations or rebuild instructions.
- Logs and public errors contain no sensitive document or query material.
- Indexing changes remain idempotent and preserve original files.
- Public contracts and client models remain synchronized.
- Relevant developer documentation and this ledger are updated.
- A capability is not labeled **Implemented** until its cited code and tests
  exist and pass.

## 13. Agent working rules

- Read this file before changing the repository.
- Inspect existing code and tests before proposing new abstractions.
- Preserve user changes and avoid unrelated rewrites.
- Prefer the smallest coherent change that honors the architecture.
- Do not bypass an application service for convenience.
- Do not add a second library or framework for a responsibility already covered
  without an explicit architectural decision record.
- Do not weaken locality, consent, authentication, path checks, parser limits,
  or log redaction to make a demo pass.
- Add deterministic fixtures; never commit real personal documents, absolute
  user paths, secrets, production queries, or embeddings derived from private
  content.
- When an upstream behavior or version is uncertain, verify it against the
  official reference and record the tested version.
- If implementation reveals that a prescribed contract is infeasible, stop and
  document the conflict and trade-offs before changing the contract.

More specific nested `AGENTS.md` files may add rules for a subtree after that
subtree exists. They may not silently contradict the privacy, security,
dependency, status, or Definition of Done rules in this root guide.
