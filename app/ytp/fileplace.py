"""Placing a finished file without ever showing a partial one (issue #119).

A copy through a temporary name in the target's folder is the one safety rule the organizer,
the podcast/music filing and the YouTube filing share. The temporary name is random, not the
target's name plus a suffix: the target may already be at the file system's 255-byte limit.
"""

from __future__ import annotations

import errno
import os
import shutil
import tempfile
from pathlib import Path


def place_file(source: Path, target: Path) -> None:
    """Copy `source` to `target` through a temporary name in `target`'s folder.

    A crash or a full disk leaves the temporary file (removed here), never a truncated file
    under the final name. The source stays where it is.
    """
    descriptor, temporary = tempfile.mkstemp(prefix=".tmp-", dir=target.parent)
    os.close(descriptor)
    try:
        shutil.copyfile(source, temporary)
        shutil.copystat(source, temporary)
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)


def move_file(source: Path, target: Path) -> None:
    """Move a file: rename when possible, `place_file` across file systems, then drop the source."""
    try:
        os.replace(source, target)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        place_file(source, target)
        source.unlink(missing_ok=True)


def write_file(target: Path, data: bytes, *, like: Path | None = None) -> None:
    """Write `data` to `target` through a temporary name in `target`'s folder (#154).

    The same safety rule as `place_file`: nothing partial ever shows under the final name, and the
    random temporary name cannot collide with the target's. `like` is a file whose permission
    bits the new file gets (the video next to a `.nfo`), so both have the same access; the owner
    is the process's, as for every file the app files. An existing target is replaced.
    """
    descriptor, temporary = tempfile.mkstemp(prefix=".tmp-", dir=target.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
        if like is not None:
            shutil.copymode(like, temporary)
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)
