"""Runtime configuration with loopback and locality invariants enforced."""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from local_knowledge.domain.models import (
    CHUNKING_VERSION,
    EMBEDDING_DIMENSIONS,
    EMBEDDING_MODEL,
    EXTRACTION_VERSION,
    SCHEMA_VERSION,
    ExtractionLimits,
)

APPLICATION_NAME = "LocalKnowledgeSearch"
LOOPBACK_HOSTNAMES = frozenset({"localhost", "localhost."})
ENV_PREFIX = "LOCAL_KNOWLEDGE_"


def is_loopback_host(host: str) -> bool:
    """Reject any host that could expose the service beyond this machine."""
    if not host:
        return False
    candidate = host.strip("[]").lower()
    if candidate in LOOPBACK_HOSTNAMES:
        return True
    try:
        return ip_address(candidate).is_loopback
    except ValueError:
        return False


def require_loopback_url(url: str, field_name: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"}:
        raise ValueError(f"{field_name} must use http or https")
    if not is_loopback_host(parts.hostname or ""):
        raise ValueError(f"{field_name} must address a loopback host")
    return url.rstrip("/")


def default_state_directory() -> Path:
    return Path.home() / "Library" / "Application Support" / APPLICATION_NAME


def default_log_directory() -> Path:
    return Path.home() / "Library" / "Logs" / APPLICATION_NAME


@dataclass(frozen=True, slots=True)
class IndexNaming:
    """Versioned physical index behind read and write aliases."""

    prefix: str = "local-knowledge-chunks"

    @property
    def fingerprint(self) -> str:
        return (
            f"s{SCHEMA_VERSION}"
            f"-{CHUNKING_VERSION}"
            f"-{EXTRACTION_VERSION}"
            f"-{EMBEDDING_MODEL}"
            f"-{EMBEDDING_DIMENSIONS}"
        )

    @property
    def physical_index(self) -> str:
        safe = self.fingerprint.replace(".", "_").replace("/", "_").lower()
        return f"{self.prefix}-{safe}"

    @property
    def read_alias(self) -> str:
        return self.prefix

    @property
    def write_alias(self) -> str:
        return f"{self.prefix}-write"


@dataclass(frozen=True, slots=True)
class RuntimeConfig:
    """Everything the composition root needs. Secrets are never stored here."""

    state_dir: Path = field(default_factory=default_state_directory)
    log_dir: Path = field(default_factory=default_log_directory)
    api_host: str = "127.0.0.1"
    api_port: int = 8765
    elasticsearch_url: str = "https://127.0.0.1:9200"
    elasticsearch_username: str = "elastic"
    elasticsearch_ca_certs: Path | None = None
    ollama_url: str = "http://127.0.0.1:11434"
    tokenizer_dir: Path | None = None
    embedding_batch_size: int = 16
    index_concurrency: int = 4
    reconcile_interval_seconds: float = 900.0
    naming: IndexNaming = field(default_factory=IndexNaming)
    limits: ExtractionLimits = field(default_factory=ExtractionLimits)

    def __post_init__(self) -> None:
        if not is_loopback_host(self.api_host):
            raise ValueError("api_host must be a loopback address")
        if not 1 <= self.api_port <= 65535:
            raise ValueError("api_port must be a valid TCP port")
        object.__setattr__(
            self,
            "elasticsearch_url",
            require_loopback_url(self.elasticsearch_url, "elasticsearch_url"),
        )
        object.__setattr__(
            self, "ollama_url", require_loopback_url(self.ollama_url, "ollama_url")
        )
        if self.embedding_batch_size <= 0:
            raise ValueError("embedding_batch_size must be positive")
        if self.index_concurrency <= 0:
            raise ValueError("index_concurrency must be positive")
        if self.reconcile_interval_seconds <= 0:
            raise ValueError("reconcile_interval_seconds must be positive")

    @property
    def database_path(self) -> Path:
        return self.state_dir / "control-plane.sqlite3"

    @property
    def default_tokenizer_dir(self) -> Path:
        """Where `provision-tokenizer` writes its output."""
        return self.state_dir / "tokenizer"

    @property
    def default_ca_certs_path(self) -> Path:
        """Conventional home for the local Elasticsearch CA certificate.

        A CA certificate is not a secret, so unlike the password it can live beside
        the rest of the application state.
        """
        return self.state_dir / "elasticsearch-ca.crt"

    def resolved(self) -> RuntimeConfig:
        """Fill in paths that provisioning is expected to have created.

        Adopting these conventions by default is what lets the CLI and the server
        run with no environment variables at all once provisioning has happened. A
        path is only adopted when it actually exists, so a missing dependency still
        fails loudly instead of being papered over.
        """
        tokenizer_dir = self.tokenizer_dir
        if tokenizer_dir is None and self.default_tokenizer_dir.is_dir():
            tokenizer_dir = self.default_tokenizer_dir
        ca_certs = self.elasticsearch_ca_certs
        if ca_certs is None and self.default_ca_certs_path.is_file():
            ca_certs = self.default_ca_certs_path
        if (
            tokenizer_dir == self.tokenizer_dir
            and ca_certs == self.elasticsearch_ca_certs
        ):
            return self
        return replace(
            self, tokenizer_dir=tokenizer_dir, elasticsearch_ca_certs=ca_certs
        )

    @classmethod
    def from_environment(cls, environ: dict[str, str] | None = None) -> RuntimeConfig:
        env = os.environ if environ is None else environ

        def read(name: str) -> str | None:
            value = env.get(f"{ENV_PREFIX}{name}")
            return value.strip() if value and value.strip() else None

        def read_path(name: str) -> Path | None:
            value = read(name)
            return Path(value).expanduser() if value else None

        defaults = cls()
        port = read("API_PORT")
        return cls(
            state_dir=read_path("STATE_DIR") or defaults.state_dir,
            log_dir=read_path("LOG_DIR") or defaults.log_dir,
            api_host=read("API_HOST") or defaults.api_host,
            api_port=int(port) if port else defaults.api_port,
            elasticsearch_url=read("ES_URL") or defaults.elasticsearch_url,
            elasticsearch_username=read("ES_USERNAME")
            or defaults.elasticsearch_username,
            elasticsearch_ca_certs=read_path("ES_CA_CERTS"),
            ollama_url=read("OLLAMA_URL") or defaults.ollama_url,
            tokenizer_dir=read_path("TOKENIZER_DIR"),
        ).resolved()
