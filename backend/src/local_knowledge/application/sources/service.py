"""Root consent, registration, and settings.

Consent is the hard boundary here. `suggested_roots` deliberately performs no
filesystem access at all: suggesting `~/Documents` must not enumerate, stat, hash,
read, or watch it. Only `approve_root`, which requires a caller-supplied path from
an explicit user action such as an OS folder picker, touches the disk.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path

from local_knowledge.application.logging import get_logger, log_event
from local_knowledge.application.security import (
    canonical_directory,
    roots_overlap,
)
from local_knowledge.domain.errors import RootNotFoundError, RootOverlapError
from local_knowledge.domain.models import (
    HealthState,
    Settings,
    WatchRoot,
    normalize_extension,
)
from local_knowledge.domain.ports import (
    Clock,
    SearchIndex,
    StateRepository,
    Watcher,
)

_LOGGER = get_logger("sources.service")

SUGGESTED_ROOT_NAMES = ("Documents", "Downloads")


@dataclass(frozen=True, slots=True)
class SuggestedRoot:
    """A suggestion, not implicit consent. Never stat'ed before approval."""

    display_path: str
    already_approved: bool


def display_path_for(path: Path) -> str:
    """Abbreviate the home directory so responses carry no raw absolute path."""
    home = Path.home()
    try:
        return str(Path("~") / path.relative_to(home))
    except ValueError:
        return str(path)


class SourceRegistrationService:
    def __init__(
        self,
        *,
        state: StateRepository,
        search_index: SearchIndex,
        watcher: Watcher,
        clock: Clock,
    ) -> None:
        self._state = state
        self._search_index = search_index
        self._watcher = watcher
        self._clock = clock

    # -- roots -------------------------------------------------------------

    def list_roots(self) -> tuple[WatchRoot, ...]:
        return self._state.list_roots()

    def suggested_roots(self) -> tuple[SuggestedRoot, ...]:
        approved = {root.canonical_path for root in self._state.list_roots()}
        home = Path.home()
        return tuple(
            SuggestedRoot(
                display_path=str(Path("~") / name),
                # Comparing strings only. Resolving would require touching disk.
                already_approved=str(home / name) in approved,
            )
            for name in SUGGESTED_ROOT_NAMES
        )

    def approve_root(
        self,
        path: Path,
        *,
        extensions: tuple[str, ...] | None = None,
        max_file_bytes: int | None = None,
    ) -> WatchRoot:
        """Register a directory the user explicitly selected.

        Nested roots are rejected rather than normalized silently: indexing a
        folder twice would produce duplicate results, and quietly dropping the
        narrower selection would hide which folders are actually being watched.
        """
        canonical = canonical_directory(path)
        existing = self._state.list_roots()
        for root in existing:
            root_path = Path(root.canonical_path)
            if root_path == canonical:
                return root
            if roots_overlap(canonical, root_path):
                raise RootOverlapError(
                    "This folder overlaps a folder you already approved. "
                    "Remove the other folder first."
                )

        root = WatchRoot(
            root_id=str(uuid.uuid4()),
            canonical_path=str(canonical),
            display_path=display_path_for(canonical),
            approved_at=self._clock.now(),
            enabled=True,
            paused=False,
            extensions=(
                tuple(normalize_extension(x) for x in extensions)
                if extensions
                else None
            ),
            max_file_bytes=max_file_bytes,
            watcher_health=HealthState.HEALTHY,
        )
        stored = self._state.add_root(root)
        self._watcher.refresh(self._state.list_roots())
        log_event(_LOGGER, 20, "root_approved", root_id=stored.root_id)
        return stored

    async def remove_root(self, root_id: str) -> None:
        """Stop watching a root and delete every derived record for it.

        Original files are never touched: only the index and the control-plane
        rows that describe them are removed.
        """
        root = self._state.get_root(root_id)
        if root is None:
            raise RootNotFoundError("That folder is not registered")

        # Stop new events first so nothing is re-added while state is torn down.
        self._state.update_root(
            WatchRoot(
                root_id=root.root_id,
                canonical_path=root.canonical_path,
                display_path=root.display_path,
                approved_at=root.approved_at,
                enabled=False,
                paused=True,
                extensions=root.extensions,
                max_file_bytes=root.max_file_bytes,
                last_scan_at=root.last_scan_at,
                watcher_health=HealthState.UNAVAILABLE,
                error_code=None,
            )
        )
        self._watcher.refresh(self._state.list_roots())
        await self._search_index.delete_root(root_id)
        self._state.remove_root(root_id)
        self._watcher.refresh(self._state.list_roots())
        log_event(_LOGGER, 20, "root_removed", root_id=root_id)

    def set_root_paused(self, root_id: str, paused: bool) -> WatchRoot:
        root = self._require_root(root_id)
        updated = WatchRoot(
            root_id=root.root_id,
            canonical_path=root.canonical_path,
            display_path=root.display_path,
            approved_at=root.approved_at,
            enabled=root.enabled,
            paused=paused,
            extensions=root.extensions,
            max_file_bytes=root.max_file_bytes,
            last_scan_at=root.last_scan_at,
            watcher_health=root.watcher_health,
            error_code=root.error_code,
        )
        self._state.update_root(updated)
        self._watcher.refresh(self._state.list_roots())
        return updated

    def _require_root(self, root_id: str) -> WatchRoot:
        root = self._state.get_root(root_id)
        if root is None:
            raise RootNotFoundError("That folder is not registered")
        return root

    # -- settings ----------------------------------------------------------

    def get_settings(self) -> Settings:
        return self._state.get_settings()

    def update_settings(self, settings: Settings) -> Settings:
        """Persist settings. Narrowing the allowlist does not delete anything.

        Sources that fall outside the new allowlist stop being refreshed and are
        removed on the next reconciliation pass, which keeps this call cheap and
        keeps deletion decisions in the indexing service where they are auditable.
        """
        updated = self._state.update_settings(settings)
        log_event(_LOGGER, 20, "settings_updated")
        return updated

    def pause_indexing(self) -> Settings:
        return self._set_paused(True)

    def resume_indexing(self) -> Settings:
        return self._set_paused(False)

    def _set_paused(self, paused: bool) -> Settings:
        current = self._state.get_settings()
        updated = self._state.update_settings(
            Settings(
                extensions=current.extensions,
                max_file_bytes=current.max_file_bytes,
                indexing_paused=paused,
                shortcut=current.shortcut,
            )
        )
        log_event(
            _LOGGER,
            20,
            "indexing_paused" if paused else "indexing_resumed",
        )
        return updated
