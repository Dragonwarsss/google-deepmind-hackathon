"""Filesystem trust-boundary validation."""

from __future__ import annotations

import os
from pathlib import Path

from local_knowledge.domain.errors import PathSecurityError
from local_knowledge.domain.models import WatchRoot


def canonical_directory(path: Path) -> Path:
    if path.is_symlink():
        raise PathSecurityError("Symbolic-link roots are not allowed")
    try:
        resolved = path.expanduser().resolve(strict=True)
    except OSError as error:
        raise PathSecurityError("The selected folder is unavailable") from error
    if not resolved.is_dir():
        raise PathSecurityError("The selected path is not a directory")
    return resolved


def canonical_file(path: Path, root: WatchRoot) -> Path:
    if path.is_symlink():
        raise PathSecurityError("Symbolic-link files are not allowed")
    try:
        resolved = path.expanduser().resolve(strict=True)
        root_path = Path(root.canonical_path).resolve(strict=True)
    except OSError as error:
        raise PathSecurityError("The file is unavailable") from error
    if not resolved.is_file():
        raise PathSecurityError("The source is not a regular file")
    if not is_within(resolved, root_path):
        raise PathSecurityError("The source is outside its approved root")
    return resolved


def is_within(path: Path, root: Path) -> bool:
    try:
        return os.path.commonpath((str(path), str(root))) == str(root)
    except ValueError:
        return False


def roots_overlap(left: Path, right: Path) -> bool:
    return is_within(left, right) or is_within(right, left)
