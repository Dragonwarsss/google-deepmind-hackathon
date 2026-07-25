"""Read-only local filesystem access.

Nothing here writes, renames, or deletes user content. Hashing streams the file
in bounded blocks so a large PDF is never loaded into memory just to fingerprint
it.
"""

from __future__ import annotations

import hashlib
import mimetypes
import os
import stat as stat_module
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from local_knowledge.domain.errors import ExtractionLimitError, PathSecurityError
from local_knowledge.domain.models import FileStat

HASH_BLOCK_BYTES: Final = 1024 * 1024

# macOS marks a cloud placeholder with SF_DATALESS: the metadata is on disk but the
# contents are not, and any read materialises the file over the network. Python's
# `stat` module does not export the constant, so it is spelled out here.
# Reference: Apple's sys/stat.h.
SF_DATALESS: Final = 0x40000000

_EXTENSION_MIME_TYPES: Final = {
    ".md": "text/markdown",
    ".pdf": "application/pdf",
    ".pptx": (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    ),
    ".txt": "text/plain",
}


class LocalFileSystemGateway:
    def walk_files(self, root: Path) -> Iterator[Path]:
        """Yield regular files under `root` in deterministic order.

        Hidden directories are pruned before descent and symlinked directories are
        never followed, so a link cannot pull the walk outside the approved root or
        create a loop.
        """
        for directory, subdirectories, filenames in os.walk(root, followlinks=False):
            subdirectories[:] = sorted(
                name
                for name in subdirectories
                if not name.startswith(".") and not Path(directory, name).is_symlink()
            )
            for filename in sorted(filenames):
                yield Path(directory, filename)

    def stat(self, path: Path) -> FileStat | None:
        try:
            result = path.lstat()
        except OSError:
            return None
        is_symlink = stat_module.S_ISLNK(result.st_mode)
        if is_symlink:
            return FileStat(
                byte_size=0,
                modified_at=datetime.fromtimestamp(result.st_mtime, tz=UTC),
                created_at=datetime.fromtimestamp(result.st_mtime, tz=UTC),
                is_regular_file=False,
                is_symlink=True,
            )
        birth_time = getattr(result, "st_birthtime", None)
        created = float(birth_time) if birth_time is not None else result.st_mtime
        return FileStat(
            byte_size=result.st_size,
            modified_at=datetime.fromtimestamp(result.st_mtime, tz=UTC),
            created_at=datetime.fromtimestamp(created, tz=UTC),
            is_regular_file=stat_module.S_ISREG(result.st_mode),
            is_symlink=False,
            is_dataless=bool(getattr(result, "st_flags", 0) & SF_DATALESS),
        )

    def sha256(self, path: Path, max_bytes: int) -> str:
        digest = hashlib.sha256()
        read = 0
        try:
            with path.open("rb") as handle:
                while True:
                    block = handle.read(HASH_BLOCK_BYTES)
                    if not block:
                        break
                    read += len(block)
                    if read > max_bytes:
                        raise ExtractionLimitError(
                            "The file grew beyond the configured size limit"
                        )
                    digest.update(block)
        except OSError as error:
            raise PathSecurityError("The file could not be read") from error
        return digest.hexdigest()

    def guess_mime_type(self, path: Path) -> str:
        known = _EXTENSION_MIME_TYPES.get(path.suffix.lower())
        if known is not None:
            return known
        guessed, _ = mimetypes.guess_type(path.name, strict=False)
        return guessed or "application/octet-stream"
