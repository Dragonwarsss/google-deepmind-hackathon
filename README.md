# Local Knowledge Search

A private, local-first knowledge index for macOS. It indexes files from folders
you explicitly approve, extracts and chunks their text, embeds them with a local
model, and serves hybrid (lexical + semantic) search over a loopback REST API and
a local MCP server.

Nothing leaves your machine. See [AGENTS.md](AGENTS.md) for the authoritative
architecture, product contracts, safety boundaries, and the feature ledger that
records the truthful implementation status of every planned capability.

## Layout

```text
backend/    Python 3.12 backend: domain, application, adapters, interfaces
infra/      Pinned single-node Elasticsearch for local development
macos/      Native SwiftUI menu-bar client and Spotlight-style search overlay
```

## Backend development

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12.

```sh
cd backend
uv venv --python 3.12
uv pip install -e ".[dev]"
uv run ruff format --check src tests
uv run ruff check src tests
uv run mypy
uv run pytest
```

Unit tests never touch the network. Tests that need Docker or Ollama are marked
`integration` and are deselected by default:

```sh
uv run pytest -m "not integration"   # default suite
uv run pytest -m integration         # requires local Elasticsearch / Ollama
```

## Native macOS app

The client requires macOS 14 or later, Xcode 26.2 or a compatible Swift 6
toolchain, and the loopback backend running on `127.0.0.1:8765`.

Build and test the Swift package:

```sh
cd macos/LocalKnowledgeSearch
swift build
swift test
```

Create the real dock-less `.app` bundle in one command:

```sh
./Scripts/build-app.sh
open "$HOME/Library/Application Support/LocalKnowledgeSearch/Builds/LocalKnowledgeSearch.app"
```

The script builds a release executable, assembles the bundle with `LSUIElement`,
clears Finder metadata, signs it, and writes it outside iCloud under the
application-support directory prescribed by `AGENTS.md`. Override the parent
directory with `LOCAL_KNOWLEDGE_APP_OUTPUT_DIR` when needed. It uses ad-hoc
signing by default; set `CODESIGN_IDENTITY` to a stable local identity when one is
available. On this development machine no stable identity exists, so macOS may
ask for the login Keychain password after every rebuild. Choose **Always Allow**
if you trust the local build. The bearer token remains in Keychain and is never
copied to a file or `UserDefaults`.

The app registers the shortcut stored by `/v1/settings` (`⌃⌥K` initially) through
Carbon, so it does not need Accessibility permission. Use the menu-bar window to
search, inspect dependency and indexing health, approve a folder through the macOS
folder picker, remove a root, pause/resume, rescan, change the extension allowlist,
or recover from a shortcut collision by saving another combination.

The microphone button at the right of the search bar starts voice input; press the
animated listening bubble to finish, or simply stop speaking and the app will
finalize the query after a short silence. Its waveform follows the live microphone
level, while the partial transcript stays in the search field; the final text runs
through the same search flow as a typed query. The first use asks for Microphone
and Speech Recognition permissions. Recognition is forced on-device with
Apple's local `SpeechAnalyzer` model on macOS 26 and
`requiresOnDeviceRecognition` on macOS 14–15. If the selected macOS language
does not have an installed local model, the app shows a visible error instead of
falling back to a network service or silently downloading one. No audio is
persisted or logged.

If `xcrun --show-sdk-path` incorrectly points at a removed Command Line Tools SDK
even though `xcode-select -p` points at Xcode, clear the stale lookup once:

```sh
xcrun --kill-cache
```

## Running it

Four one-time steps, then the server.

### 1. Store the Elasticsearch password in the Keychain

Secrets never live in files or environment variables. Generate one and store it:

```sh
python3 -c 'import secrets; print(secrets.token_urlsafe(24))' | \
  security add-generic-password -U \
    -s com.localknowledge.LocalKnowledgeSearch \
    -a elasticsearch-password -w "$(cat)"
```

### 2. Start Elasticsearch

```sh
cd infra
export ELASTIC_PASSWORD="$(security find-generic-password \
  -s com.localknowledge.LocalKnowledgeSearch -a elasticsearch-password -w)"
docker compose up -d
```

Wait for the container to report healthy, then copy out the CA it generated:

```sh
mkdir -p certs
docker cp local-knowledge-elasticsearch:\
/usr/share/elasticsearch/config/certs/http_ca.crt ./certs/http_ca.crt
```

### 3. Pull the embedding model

```sh
ollama pull embeddinggemma
```

### 4. Provision tokenizer assets

Chunk sizes are measured in real model tokens, so a tokenizer is required. It is
built from the GGUF blob Ollama just downloaded — no credentials, no network:

```sh
cd backend
uv run local-knowledge provision-tokenizer
```

### 5. Run the server

```sh
cd backend
export LOCAL_KNOWLEDGE_ES_CA_CERTS="$PWD/../infra/certs/http_ca.crt"
export LOCAL_KNOWLEDGE_TOKENIZER_DIR="$HOME/Library/Application Support/LocalKnowledgeSearch/tokenizer"
uv run local-knowledge-api
```

It binds `127.0.0.1:8765` and serves REST under `/v1` plus MCP Streamable HTTP
under `/mcp`. The bearer token is generated into the Keychain on first use:

```sh
export TOKEN="$(security find-generic-password \
  -s com.localknowledge.LocalKnowledgeSearch -a api-bearer-token -w)"
```

## Searching from the terminal

The CLI is the quickest way to try queries. It calls the same application service
as REST and MCP, and after provisioning it needs no environment variables:

```sh
cd backend

uv run local-knowledge search invoice reconciliation
uv run local-knowledge search rollback a failed release -n 5
uv run local-knowledge search contract clause -e .pdf        # one file type
uv run local-knowledge search notes -e .md -e .txt           # several
uv run local-knowledge search budget --root-id <root_id>      # one folder
uv run local-knowledge search anything --json                 # machine-readable

uv run local-knowledge open <source_id>                       # opens in Finder's default app
```

Other useful commands:

```sh
uv run local-knowledge status     # dependency health, counters, failures by code
uv run local-knowledge roots      # approved folders and their root_ids
uv run local-knowledge rescan     # force a reconciliation pass
uv run local-knowledge pause      # stop indexing without losing queued work
```

## Trying the HTTP API

```sh
# Health needs no credential; everything else does.
curl -s http://127.0.0.1:8765/health

# Dependency health and index counters.
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/v1/status

# Approve a folder. Nothing is read until you do this.
curl -s -X POST http://127.0.0.1:8765/v1/sources \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d "{\"path\":\"$HOME/Documents/SomeFolder\"}"

# Search once source_count has caught up.
curl -s -X POST http://127.0.0.1:8765/v1/search \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"query":"whatever you are looking for","limit":5}'

# Open an indexed source after server-side path validation. No path crosses REST.
curl -s -X POST \
  "http://127.0.0.1:8765/v1/sources/<source_id>/open" \
  -H "Authorization: Bearer $TOKEN"
```

Add, edit, or delete a file inside an approved folder and the index follows within
a few seconds without any further action. `local-knowledge status` and
`local-knowledge roots` report the same state from the terminal, and
`local-knowledge remove-root <root_id>` deletes every derived record for a folder
while leaving your files untouched.

To connect an MCP client, point it at `http://127.0.0.1:8765/mcp/` with the same
bearer token, or launch `local-knowledge-mcp` for stdio.
