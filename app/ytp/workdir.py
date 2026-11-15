"""The work folders of the download workers (issues #91, #128).

Every worker downloads into `downloads/incomplete/<kind>/<key>/` and removes that folder when the
job ends, however it ends. A crash can leave one behind, and a cancel is one more way to end
that must leave nothing: at start each worker sweeps the folders of its own kind.

`downloads/incomplete/` is also qBittorrent's temp path, so a torrent whose root folder is named
`youtube`, `podcasts` or `direct` lives in the same place. The sweep therefore removes only a
folder that carries the marker file the worker wrote when it made it; whatever else is there
(a torrent's half-finished files, anything a person put in) is left alone.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)

MARKER = ".ytp-workdir"


def create(path: Path) -> None:
    """Make the work folder (with its parents) and mark it as ours."""
    path.mkdir(parents=True)
    (path / MARKER).write_bytes(b"")


def is_ours(path: Path) -> bool:
    """A real folder (not a link to one) that holds our marker (a regular file, not a link)."""
    marker = path / MARKER
    return path.is_dir() and not path.is_symlink() and marker.is_file() and not marker.is_symlink()


def sweep(root: Path) -> int:
    """Remove the marked work folders directly under `root`. Returns how many were removed.

    Nothing without the marker is touched, and a link is never followed or removed."""
    if not root.is_dir() or root.is_symlink():
        return 0
    removed = 0
    for child in root.iterdir():
        if is_ours(child):
            shutil.rmtree(child, ignore_errors=True)
            removed += 1
    if removed:
        logger.info("removed work folders left by an earlier run", extra={"count": removed})
    return removed
