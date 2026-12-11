"""Backups to three places (computer, flash drive, cloud folder). Phase 3, not built.

Plan:
- Copy the log, the SQLite store and the latest chain hash to each target folder.
- Store the latest hash separately so a truncated log can be detected.
- The cloud folder is a local synced folder (OneDrive, etc.). This module never
  uploads anything itself. Disclose in README that syncing sends data off the machine.
"""

from __future__ import annotations

from pathlib import Path


def backup(sources: list[Path], targets: list[Path]) -> None:
    raise NotImplementedError("Phase 3")
