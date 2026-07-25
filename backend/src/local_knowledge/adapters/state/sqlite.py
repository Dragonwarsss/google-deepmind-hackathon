"""SQLite control plane: settings, roots, source registry, and index jobs.

WAL mode keeps a long-running reader (status, search) from blocking the indexing
writer. Every statement is parameterized. This database owns no document text and
no secrets: it stores only file metadata, versions, and job bookkeeping.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Final

from local_knowledge.application.logging import get_logger
from local_knowledge.domain.models import (
    HealthState,
    IndexJob,
    IndexJobKind,
    IndexJobState,
    Settings,
    SourceDocument,
    SourceStatus,
    WatchRoot,
    normalize_extension,
    require_utc,
    utc_now,
)

_LOGGER = get_logger("state.sqlite")

SETTINGS_ROW_ID: Final = 1

MIGRATIONS: Final[tuple[tuple[int, str], ...]] = (
    (
        1,
        """
        CREATE TABLE settings (
            id              INTEGER PRIMARY KEY CHECK (id = 1),
            extensions      TEXT    NOT NULL,
            max_file_bytes  INTEGER NOT NULL,
            indexing_paused INTEGER NOT NULL,
            shortcut        TEXT    NOT NULL
        );

        CREATE TABLE runtime_state (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE watch_roots (
            root_id        TEXT PRIMARY KEY,
            canonical_path TEXT    NOT NULL UNIQUE,
            display_path   TEXT    NOT NULL,
            approved_at    TEXT    NOT NULL,
            enabled        INTEGER NOT NULL,
            paused         INTEGER NOT NULL,
            extensions     TEXT,
            max_file_bytes INTEGER,
            last_scan_at   TEXT,
            watcher_health TEXT    NOT NULL,
            error_code     TEXT
        );

        CREATE TABLE sources (
            source_id            TEXT PRIMARY KEY,
            root_id              TEXT    NOT NULL
                                 REFERENCES watch_roots(root_id) ON DELETE CASCADE,
            canonical_uri        TEXT    NOT NULL,
            canonical_path       TEXT    NOT NULL UNIQUE,
            display_name         TEXT    NOT NULL,
            mime_type            TEXT    NOT NULL,
            extension            TEXT    NOT NULL,
            byte_size            INTEGER NOT NULL,
            content_sha256       TEXT    NOT NULL,
            created_at           TEXT    NOT NULL,
            modified_at          TEXT    NOT NULL,
            indexed_at           TEXT    NOT NULL,
            status               TEXT    NOT NULL,
            source_type          TEXT    NOT NULL,
            extraction_version   TEXT    NOT NULL,
            chunking_version     TEXT    NOT NULL,
            embedding_model      TEXT    NOT NULL,
            embedding_dimensions INTEGER NOT NULL,
            schema_version       INTEGER NOT NULL,
            error_code           TEXT,
            error_message        TEXT
        );

        CREATE INDEX sources_root_idx ON sources(root_id);
        CREATE INDEX sources_content_idx ON sources(root_id, content_sha256, byte_size);
        CREATE INDEX sources_recent_idx ON sources(modified_at DESC);
        CREATE INDEX sources_status_idx ON sources(status);

        CREATE TABLE index_jobs (
            job_id        TEXT PRIMARY KEY,
            kind          TEXT    NOT NULL,
            state         TEXT    NOT NULL,
            root_id       TEXT    NOT NULL,
            source_id     TEXT,
            attempt_count INTEGER NOT NULL,
            created_at    TEXT    NOT NULL,
            updated_at    TEXT    NOT NULL,
            error_code    TEXT,
            retry_at      TEXT
        );

        CREATE INDEX index_jobs_state_idx ON index_jobs(state, retry_at);
        CREATE INDEX index_jobs_root_idx ON index_jobs(root_id);
        """,
    ),
)


def _to_iso(value: datetime) -> str:
    return require_utc(value, "timestamp").isoformat()


def _from_iso(value: str) -> datetime:
    return require_utc(datetime.fromisoformat(value), "timestamp")


def _optional_iso(value: datetime | None) -> str | None:
    return None if value is None else _to_iso(value)


def _optional_from_iso(value: str | None) -> datetime | None:
    return None if value is None else _from_iso(value)


def _pack_extensions(extensions: Iterable[str]) -> str:
    return ",".join(sorted({normalize_extension(x) for x in extensions}))


def _unpack_extensions(value: str) -> tuple[str, ...]:
    return tuple(sorted({x for x in value.split(",") if x}))


class SqliteStateRepository:
    """Thread-safe synchronous state repository.

    The watcher thread, the indexing worker, and request handlers all reach this
    object, so one connection is guarded by a reentrant lock rather than opening
    a connection per caller.
    """

    def __init__(self, database_path: Path) -> None:
        self._database_path = database_path
        self._lock = threading.RLock()
        self._connection: sqlite3.Connection | None = None

    # -- lifecycle ---------------------------------------------------------

    def initialize(self) -> None:
        with self._lock:
            self._database_path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(
                self._database_path, check_same_thread=False, isolation_level=None
            )
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=NORMAL")
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=5000")
            self._connection = connection
            self._migrate(connection)
            self._ensure_settings_row(connection)

    def close(self) -> None:
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

    def health(self) -> HealthState:
        try:
            with self._lock:
                self._require_connection().execute("SELECT 1").fetchone()
        except sqlite3.Error:
            _LOGGER.warning("sqlite_unavailable", extra={"fields": {}})
            return HealthState.UNAVAILABLE
        return HealthState.HEALTHY

    def _require_connection(self) -> sqlite3.Connection:
        if self._connection is None:
            raise sqlite3.ProgrammingError("The state repository is not initialized")
        return self._connection

    @staticmethod
    def _migrate(connection: sqlite3.Connection) -> None:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        applied = {
            int(row["version"])
            for row in connection.execute("SELECT version FROM schema_migrations")
        }
        for version, script in MIGRATIONS:
            if version in applied:
                continue
            with connection:
                connection.execute("BEGIN")
                connection.executescript(script)
                connection.execute(
                    "INSERT INTO schema_migrations(version, applied_at)"
                    " VALUES (?, datetime('now'))",
                    (version,),
                )

    @staticmethod
    def _ensure_settings_row(connection: sqlite3.Connection) -> None:
        defaults = Settings()
        connection.execute(
            "INSERT OR IGNORE INTO settings"
            "(id, extensions, max_file_bytes, indexing_paused, shortcut)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                SETTINGS_ROW_ID,
                _pack_extensions(defaults.extensions),
                defaults.max_file_bytes,
                int(defaults.indexing_paused),
                defaults.shortcut,
            ),
        )

    # -- runtime state -----------------------------------------------------

    def get_runtime_value(self, key: str) -> str | None:
        with self._lock:
            row = (
                self._require_connection()
                .execute("SELECT value FROM runtime_state WHERE key = ?", (key,))
                .fetchone()
            )
        return None if row is None else str(row["value"])

    def set_runtime_value(self, key: str, value: str) -> None:
        with self._lock:
            self._require_connection().execute(
                "INSERT INTO runtime_state(key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    # -- settings ----------------------------------------------------------

    def get_settings(self) -> Settings:
        with self._lock:
            row = (
                self._require_connection()
                .execute(
                    "SELECT extensions, max_file_bytes, indexing_paused, shortcut"
                    " FROM settings WHERE id = ?",
                    (SETTINGS_ROW_ID,),
                )
                .fetchone()
            )
        if row is None:
            return Settings()
        return Settings(
            extensions=_unpack_extensions(row["extensions"]),
            max_file_bytes=int(row["max_file_bytes"]),
            indexing_paused=bool(row["indexing_paused"]),
            shortcut=row["shortcut"],
        )

    def update_settings(self, settings: Settings) -> Settings:
        with self._lock:
            self._require_connection().execute(
                "UPDATE settings SET extensions = ?, max_file_bytes = ?,"
                " indexing_paused = ?, shortcut = ? WHERE id = ?",
                (
                    _pack_extensions(settings.extensions),
                    settings.max_file_bytes,
                    int(settings.indexing_paused),
                    settings.shortcut,
                    SETTINGS_ROW_ID,
                ),
            )
        return self.get_settings()

    # -- roots -------------------------------------------------------------

    def list_roots(self) -> tuple[WatchRoot, ...]:
        with self._lock:
            rows = (
                self._require_connection()
                .execute("SELECT * FROM watch_roots ORDER BY canonical_path")
                .fetchall()
            )
        return tuple(self._row_to_root(row) for row in rows)

    def get_root(self, root_id: str) -> WatchRoot | None:
        with self._lock:
            row = (
                self._require_connection()
                .execute("SELECT * FROM watch_roots WHERE root_id = ?", (root_id,))
                .fetchone()
            )
        return None if row is None else self._row_to_root(row)

    def get_root_by_path(self, canonical_path: str) -> WatchRoot | None:
        with self._lock:
            row = (
                self._require_connection()
                .execute(
                    "SELECT * FROM watch_roots WHERE canonical_path = ?",
                    (canonical_path,),
                )
                .fetchone()
            )
        return None if row is None else self._row_to_root(row)

    def add_root(self, root: WatchRoot) -> WatchRoot:
        with self._lock:
            self._require_connection().execute(
                "INSERT INTO watch_roots(root_id, canonical_path, display_path,"
                " approved_at, enabled, paused, extensions, max_file_bytes,"
                " last_scan_at, watcher_health, error_code)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    root.root_id,
                    root.canonical_path,
                    root.display_path,
                    _to_iso(root.approved_at),
                    int(root.enabled),
                    int(root.paused),
                    None
                    if root.extensions is None
                    else _pack_extensions(root.extensions),
                    root.max_file_bytes,
                    _optional_iso(root.last_scan_at),
                    str(root.watcher_health),
                    root.error_code,
                ),
            )
        return root

    def update_root(self, root: WatchRoot) -> WatchRoot:
        with self._lock:
            self._require_connection().execute(
                "UPDATE watch_roots SET display_path = ?, enabled = ?, paused = ?,"
                " extensions = ?, max_file_bytes = ?, watcher_health = ?,"
                " error_code = ? WHERE root_id = ?",
                (
                    root.display_path,
                    int(root.enabled),
                    int(root.paused),
                    None
                    if root.extensions is None
                    else _pack_extensions(root.extensions),
                    root.max_file_bytes,
                    str(root.watcher_health),
                    root.error_code,
                    root.root_id,
                ),
            )
        return root

    def remove_root(self, root_id: str) -> None:
        with self._lock:
            connection = self._require_connection()
            with connection:
                connection.execute("BEGIN")
                connection.execute("DELETE FROM sources WHERE root_id = ?", (root_id,))
                connection.execute(
                    "DELETE FROM index_jobs WHERE root_id = ?", (root_id,)
                )
                connection.execute(
                    "DELETE FROM watch_roots WHERE root_id = ?", (root_id,)
                )

    def update_root_scan(self, root_id: str) -> None:
        with self._lock:
            self._require_connection().execute(
                "UPDATE watch_roots SET last_scan_at = ? WHERE root_id = ?",
                (_to_iso(utc_now()), root_id),
            )

    def update_root_health(
        self, root_id: str, health: HealthState, error_code: str | None
    ) -> None:
        with self._lock:
            self._require_connection().execute(
                "UPDATE watch_roots SET watcher_health = ?, error_code = ?"
                " WHERE root_id = ?",
                (str(health), error_code, root_id),
            )

    def last_scan_at(self) -> datetime | None:
        with self._lock:
            row = (
                self._require_connection()
                .execute("SELECT MAX(last_scan_at) AS value FROM watch_roots")
                .fetchone()
            )
        return None if row is None else _optional_from_iso(row["value"])

    @staticmethod
    def _row_to_root(row: sqlite3.Row) -> WatchRoot:
        packed = row["extensions"]
        return WatchRoot(
            root_id=row["root_id"],
            canonical_path=row["canonical_path"],
            display_path=row["display_path"],
            approved_at=_from_iso(row["approved_at"]),
            enabled=bool(row["enabled"]),
            paused=bool(row["paused"]),
            extensions=_unpack_extensions(packed) if packed else None,
            max_file_bytes=row["max_file_bytes"],
            last_scan_at=_optional_from_iso(row["last_scan_at"]),
            watcher_health=HealthState(row["watcher_health"]),
            error_code=row["error_code"],
        )

    # -- sources -----------------------------------------------------------

    def get_source(self, source_id: str) -> SourceDocument | None:
        with self._lock:
            row = (
                self._require_connection()
                .execute("SELECT * FROM sources WHERE source_id = ?", (source_id,))
                .fetchone()
            )
        return None if row is None else self._row_to_source(row)

    def get_source_by_path(self, canonical_path: str) -> SourceDocument | None:
        with self._lock:
            row = (
                self._require_connection()
                .execute(
                    "SELECT * FROM sources WHERE canonical_path = ?", (canonical_path,)
                )
                .fetchone()
            )
        return None if row is None else self._row_to_source(row)

    def list_sources(self, root_id: str | None = None) -> tuple[SourceDocument, ...]:
        with self._lock:
            connection = self._require_connection()
            if root_id is None:
                rows = connection.execute(
                    "SELECT * FROM sources ORDER BY canonical_path"
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM sources WHERE root_id = ? ORDER BY canonical_path",
                    (root_id,),
                ).fetchall()
        return tuple(self._row_to_source(row) for row in rows)

    def count_sources(self) -> int:
        with self._lock:
            row = (
                self._require_connection()
                .execute(
                    "SELECT COUNT(*) AS value FROM sources WHERE status = ?",
                    (str(SourceStatus.INDEXED),),
                )
                .fetchone()
            )
        return 0 if row is None else int(row["value"])

    def recent_sources(
        self, limit: int, root_ids: tuple[str, ...], extensions: tuple[str, ...]
    ) -> tuple[SourceDocument, ...]:
        if limit <= 0:
            return ()
        clauses = ["status = ?"]
        parameters: list[object] = [str(SourceStatus.INDEXED)]
        if root_ids:
            clauses.append(f"root_id IN ({','.join('?' * len(root_ids))})")
            parameters.extend(root_ids)
        if extensions:
            normalized = sorted({normalize_extension(x) for x in extensions})
            clauses.append(f"extension IN ({','.join('?' * len(normalized))})")
            parameters.extend(normalized)
        parameters.append(limit)
        statement = (
            f"SELECT * FROM sources WHERE {' AND '.join(clauses)}"
            " ORDER BY MAX(indexed_at, modified_at) DESC, source_id LIMIT ?"
        )
        with self._lock:
            rows = self._require_connection().execute(statement, parameters).fetchall()
        return tuple(self._row_to_source(row) for row in rows)

    def find_source_by_content(
        self, root_id: str, content_sha256: str, byte_size: int
    ) -> SourceDocument | None:
        with self._lock:
            rows = (
                self._require_connection()
                .execute(
                    "SELECT * FROM sources WHERE root_id = ? AND content_sha256 = ?"
                    " AND byte_size = ? ORDER BY source_id",
                    (root_id, content_sha256, byte_size),
                )
                .fetchall()
            )
        # A rename is only confidently matched when exactly one source has these
        # bytes. Duplicate content must fall back to delete-plus-add.
        return self._row_to_source(rows[0]) if len(rows) == 1 else None

    def upsert_source(self, source: SourceDocument) -> None:
        with self._lock:
            self._require_connection().execute(
                "INSERT INTO sources(source_id, root_id, canonical_uri,"
                " canonical_path, display_name, mime_type, extension, byte_size,"
                " content_sha256, created_at, modified_at, indexed_at, status,"
                " source_type, extraction_version, chunking_version,"
                " embedding_model, embedding_dimensions, schema_version,"
                " error_code, error_message)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
                " ?, ?)"
                " ON CONFLICT(source_id) DO UPDATE SET"
                " root_id = excluded.root_id,"
                " canonical_uri = excluded.canonical_uri,"
                " canonical_path = excluded.canonical_path,"
                " display_name = excluded.display_name,"
                " mime_type = excluded.mime_type,"
                " extension = excluded.extension,"
                " byte_size = excluded.byte_size,"
                " content_sha256 = excluded.content_sha256,"
                " created_at = excluded.created_at,"
                " modified_at = excluded.modified_at,"
                " indexed_at = excluded.indexed_at,"
                " status = excluded.status,"
                " source_type = excluded.source_type,"
                " extraction_version = excluded.extraction_version,"
                " chunking_version = excluded.chunking_version,"
                " embedding_model = excluded.embedding_model,"
                " embedding_dimensions = excluded.embedding_dimensions,"
                " schema_version = excluded.schema_version,"
                " error_code = excluded.error_code,"
                " error_message = excluded.error_message",
                (
                    source.source_id,
                    source.root_id,
                    source.canonical_uri,
                    source.canonical_path,
                    source.display_name,
                    source.mime_type,
                    source.extension,
                    source.byte_size,
                    source.content_sha256,
                    _to_iso(source.created_at),
                    _to_iso(source.modified_at),
                    _to_iso(source.indexed_at),
                    str(source.status),
                    source.source_type,
                    source.extraction_version,
                    source.chunking_version,
                    source.embedding_model,
                    source.embedding_dimensions,
                    source.schema_version,
                    source.error_code,
                    source.error_message,
                ),
            )

    def delete_source(self, source_id: str) -> None:
        with self._lock:
            self._require_connection().execute(
                "DELETE FROM sources WHERE source_id = ?", (source_id,)
            )

    def delete_root_sources(self, root_id: str) -> tuple[str, ...]:
        with self._lock:
            connection = self._require_connection()
            rows = connection.execute(
                "SELECT source_id FROM sources WHERE root_id = ?", (root_id,)
            ).fetchall()
            connection.execute("DELETE FROM sources WHERE root_id = ?", (root_id,))
        return tuple(row["source_id"] for row in rows)

    @staticmethod
    def _row_to_source(row: sqlite3.Row) -> SourceDocument:
        return SourceDocument(
            source_id=row["source_id"],
            root_id=row["root_id"],
            canonical_uri=row["canonical_uri"],
            canonical_path=row["canonical_path"],
            display_name=row["display_name"],
            mime_type=row["mime_type"],
            extension=row["extension"],
            byte_size=int(row["byte_size"]),
            content_sha256=row["content_sha256"],
            created_at=_from_iso(row["created_at"]),
            modified_at=_from_iso(row["modified_at"]),
            indexed_at=_from_iso(row["indexed_at"]),
            status=SourceStatus(row["status"]),
            source_type=row["source_type"],
            extraction_version=row["extraction_version"],
            chunking_version=row["chunking_version"],
            embedding_model=row["embedding_model"],
            embedding_dimensions=int(row["embedding_dimensions"]),
            schema_version=int(row["schema_version"]),
            error_code=row["error_code"],
            error_message=row["error_message"],
        )

    # -- jobs --------------------------------------------------------------

    def upsert_job(self, job: IndexJob) -> None:
        with self._lock:
            self._require_connection().execute(
                "INSERT INTO index_jobs(job_id, kind, state, root_id, source_id,"
                " attempt_count, created_at, updated_at, error_code, retry_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(job_id) DO UPDATE SET"
                " kind = excluded.kind,"
                " state = excluded.state,"
                " root_id = excluded.root_id,"
                " source_id = excluded.source_id,"
                " attempt_count = excluded.attempt_count,"
                " updated_at = excluded.updated_at,"
                " error_code = excluded.error_code,"
                " retry_at = excluded.retry_at",
                (
                    job.job_id,
                    str(job.kind),
                    str(job.state),
                    job.root_id,
                    job.source_id,
                    job.attempt_count,
                    _to_iso(job.created_at),
                    _to_iso(job.updated_at),
                    job.error_code,
                    _optional_iso(job.retry_at),
                ),
            )

    def get_job(self, job_id: str) -> IndexJob | None:
        with self._lock:
            row = (
                self._require_connection()
                .execute("SELECT * FROM index_jobs WHERE job_id = ?", (job_id,))
                .fetchone()
            )
        return None if row is None else self._row_to_job(row)

    def claim_due_jobs(self, now: datetime, limit: int) -> tuple[IndexJob, ...]:
        """Atomically move up to `limit` due pending jobs into the running state."""
        if limit <= 0:
            return ()
        timestamp = _to_iso(now)
        with self._lock:
            connection = self._require_connection()
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                rows = connection.execute(
                    "SELECT * FROM index_jobs WHERE state = ?"
                    " AND (retry_at IS NULL OR retry_at <= ?)"
                    " ORDER BY created_at, job_id LIMIT ?",
                    (str(IndexJobState.PENDING), timestamp, limit),
                ).fetchall()
                for row in rows:
                    connection.execute(
                        "UPDATE index_jobs SET state = ?, attempt_count = ?,"
                        " updated_at = ? WHERE job_id = ?",
                        (
                            str(IndexJobState.RUNNING),
                            int(row["attempt_count"]) + 1,
                            timestamp,
                            row["job_id"],
                        ),
                    )
        return tuple(
            IndexJob(
                job_id=row["job_id"],
                kind=IndexJobKind(row["kind"]),
                state=IndexJobState.RUNNING,
                root_id=row["root_id"],
                source_id=row["source_id"],
                attempt_count=int(row["attempt_count"]) + 1,
                created_at=_from_iso(row["created_at"]),
                updated_at=now,
                error_code=row["error_code"],
                retry_at=_optional_from_iso(row["retry_at"]),
            )
            for row in rows
        )

    def requeue_interrupted_jobs(self, now: datetime) -> int:
        """Return jobs left running by a crash to the queue so work resumes."""
        with self._lock:
            cursor = self._require_connection().execute(
                "UPDATE index_jobs SET state = ?, updated_at = ?, retry_at = NULL"
                " WHERE state = ?",
                (str(IndexJobState.PENDING), _to_iso(now), str(IndexJobState.RUNNING)),
            )
        return cursor.rowcount if cursor.rowcount > 0 else 0

    def active_and_queued_jobs(self) -> tuple[int, int]:
        with self._lock:
            rows = (
                self._require_connection()
                .execute(
                    "SELECT state, COUNT(*) AS value FROM index_jobs"
                    " WHERE state IN (?, ?) GROUP BY state",
                    (str(IndexJobState.RUNNING), str(IndexJobState.PENDING)),
                )
                .fetchall()
            )
        counts = {row["state"]: int(row["value"]) for row in rows}
        return (
            counts.get(str(IndexJobState.RUNNING), 0),
            counts.get(str(IndexJobState.PENDING), 0),
        )

    def failure_counts(self) -> tuple[tuple[str, int], ...]:
        with self._lock:
            rows = (
                self._require_connection()
                .execute(
                    "SELECT COALESCE(error_code, 'unknown') AS code, COUNT(*) AS value"
                    " FROM sources WHERE status = ? GROUP BY code ORDER BY code",
                    (str(SourceStatus.FAILED),),
                )
                .fetchall()
            )
        return tuple((row["code"], int(row["value"])) for row in rows)

    def prune_jobs(self, states: Sequence[IndexJobState], before: datetime) -> int:
        if not states:
            return 0
        placeholders = ",".join("?" * len(states))
        with self._lock:
            cursor = self._require_connection().execute(
                f"DELETE FROM index_jobs WHERE state IN ({placeholders})"
                " AND updated_at < ?",
                (*(str(state) for state in states), _to_iso(before)),
            )
        return cursor.rowcount if cursor.rowcount > 0 else 0

    @staticmethod
    def _row_to_job(row: sqlite3.Row) -> IndexJob:
        return IndexJob(
            job_id=row["job_id"],
            kind=IndexJobKind(row["kind"]),
            state=IndexJobState(row["state"]),
            root_id=row["root_id"],
            source_id=row["source_id"],
            attempt_count=int(row["attempt_count"]),
            created_at=_from_iso(row["created_at"]),
            updated_at=_from_iso(row["updated_at"]),
            error_code=row["error_code"],
            retry_at=_optional_from_iso(row["retry_at"]),
        )
