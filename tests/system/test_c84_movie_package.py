"""A package of several films is hardlinked into the library on this machine (issue #84).

The unit tests prove the naming and the filter with temporary files; this one runs the real
organizer on the VM's filesystem and checks the property the library depends on: every film is
one file with two names, so the torrent keeps seeding while Jellyfin reads the library.
"""

from __future__ import annotations

import os
from pathlib import Path

from tests.helpers.app import ENV
from ytp import organizer as org
from ytp.clients.jellyfin import LibraryRefresher
from ytp.clients.qbittorrent import Torrent
from ytp.config import Settings
from ytp.jobs import Job


class Refresher(LibraryRefresher):
    def __init__(self) -> None:
        super().__init__(None)
        self.requested: list[str | None] = []

    def request_refresh(self, folder: str | None = None, *, immediate: bool = False) -> None:
        self.requested.append(folder)


def test_a_package_puts_each_film_into_the_library_as_a_hardlink(tmp_path: Path):
    data = tmp_path / "data"
    pack = data / "downloads" / "movies" / "trilogy"
    pack.mkdir(parents=True)
    for name in ENV.values():
        (data / name).mkdir()
    first = pack / "Film.One.2001.1080p.mkv"
    second = pack / "Film.Two.2002.1080p.mkv"
    first.write_bytes(b"first film")
    second.write_bytes(b"second film")
    (pack / "sample.mkv").write_bytes(b"sample")

    refresher = Refresher()
    organizer = org.FileOrganizer(Settings.from_env({**ENV, "DATA_ROOT": str(data)}), refresher)
    job = Job(
        1,
        "magnet",
        "a" * 40,
        {"type": "movies", "title": "Trilogy", "year": 2000, "paket": True},
        "organizing",
        None,
        "",
        "",
    )
    torrent = Torrent.from_api(
        {
            "hash": "a" * 40,
            "name": "trilogy",
            "state": "uploading",
            "progress": 1,
            "content_path": str(pack),
        }
    )

    note = organizer(job, torrent)

    library = data / "Filme"
    targets = [
        library / "Film One (2001)" / "Film One (2001).mkv",
        library / "Film Two (2002)" / "Film Two (2002).mkv",
    ]
    for source, target in zip((first, second), targets, strict=True):
        assert target.is_file(), target
        assert os.path.samestat(source.stat(), target.stat())
        assert source.stat().st_nlink == 2, "one file, two names: the torrent keeps seeding"
    assert not (library / "Sample").exists()
    assert note == "1 of 3 files skipped: sample.mkv: sample, extra or trailer"
    assert refresher.requested == ["Filme"]
