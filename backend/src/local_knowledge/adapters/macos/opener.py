"""Opening a validated file in the user's default macOS application.

This adapter performs no validation of its own: containment, symlink, and
regular-file checks are the application's contract and have already run by the
time `open` is called. It receives an already-canonicalized path and nothing else.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from local_knowledge.application.logging import get_logger, log_event
from local_knowledge.domain.errors import DependencyUnavailableError

_LOGGER = get_logger("macos.opener")


class MacOsFileOpener:
    def __init__(self, launcher: str = "/usr/bin/open") -> None:
        self._launcher = launcher

    def open(self, path: Path) -> None:
        if not Path(self._launcher).is_file() and shutil.which(self._launcher) is None:
            raise DependencyUnavailableError(
                "The macOS open command is unavailable on this system"
            )
        try:
            subprocess.run(
                [self._launcher, "--", str(path)],
                check=True,
                capture_output=True,
                timeout=15,
            )
        except subprocess.CalledProcessError as error:
            raise DependencyUnavailableError(
                "macOS declined to open this file"
            ) from error
        except subprocess.TimeoutExpired as error:
            raise DependencyUnavailableError("Opening this file timed out") from error
        log_event(_LOGGER, 20, "source_opened")
