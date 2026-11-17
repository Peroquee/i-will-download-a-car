"""The shared file-placement rule (issue #119): no partial file under the final name."""

from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest

from ytp import fileplace


def make_source(tmp_path: Path, content: bytes = b"data") -> Path:
    source = tmp_path / "source.bin"
    source.write_bytes(content)
    return source


def test_place_file_copies_and_keeps_the_source(tmp_path):
    source = make_source(tmp_path)
    target = tmp_path / "library" / "target.bin"
    target.parent.mkdir()
    fileplace.place_file(source, target)
    assert target.read_bytes() == b"data"
    assert source.read_bytes() == b"data"


def test_place_file_leaves_no_partial_file_when_the_copy_fails(tmp_path, monkeypatch):
    source = make_source(tmp_path)
    target = tmp_path / "target.bin"

    def broken_copy(src, dst, *args, **kwargs):
        Path(dst).write_bytes(b"half")
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(fileplace.shutil, "copyfile", broken_copy)
    with pytest.raises(OSError, match="No space left"):
        fileplace.place_file(source, target)
    assert not target.exists()
    assert not list(tmp_path.glob(".tmp-*"))


def test_move_file_renames_and_removes_the_source(tmp_path):
    source = make_source(tmp_path)
    target = tmp_path / "target.bin"
    fileplace.move_file(source, target)
    assert target.read_bytes() == b"data"
    assert not source.exists()


def test_move_file_copies_across_file_systems_and_removes_the_source(tmp_path, monkeypatch):
    source = make_source(tmp_path)
    target = tmp_path / "target.bin"
    real_replace = os.replace

    def cross_device(src, dst):
        if Path(src) == source:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real_replace(src, dst)

    monkeypatch.setattr(fileplace.os, "replace", cross_device)
    fileplace.move_file(source, target)
    assert target.read_bytes() == b"data"
    assert not source.exists()
    assert not list(tmp_path.glob(".tmp-*"))


def test_move_file_does_not_hide_other_errors(tmp_path, monkeypatch):
    source = make_source(tmp_path)
    target = tmp_path / "target.bin"

    def refused(src, dst):
        raise OSError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(fileplace.os, "replace", refused)
    with pytest.raises(OSError, match="Permission denied"):
        fileplace.move_file(source, target)
    assert source.exists()
    assert not target.exists()
