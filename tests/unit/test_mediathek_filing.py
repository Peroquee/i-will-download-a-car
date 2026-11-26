# ruff: noqa: E501
"""Filing a Mediathek episode as a series episode (issue #154): the file name with the episode
title, the `.nfo`, its containment and permissions, and what a failed download says about the
item. The direct worker with a fake fetcher and a real database; no network."""

from __future__ import annotations

import os
import stat
from datetime import date
from xml.etree import ElementTree

import pytest

from tests.helpers.app import ENV
from ytp import jobs
from ytp.config import Settings
from ytp.db import Database
from ytp.direct_jobs import (
    JOB_TYPE,
    DirectJobMetadata,
    DirectWorker,
    failure_kind,
    job_external_id,
)
from ytp.fileplace import write_file
from ytp.jobs_api import job_label
from ytp.metadata import SeriesMetadata, sanitize_name
from ytp.organizer import plan_series
from ytp.safefetch import Fetched, FetchError

URL = "https://ctv-videos.daserste.de/int/2026/10/20/x/episode.mp4"
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 200


class FakeFetcher:
    def __init__(self):
        self.answer: bytes | FetchError = MP4

    def download(self, url, destination, *, kind, max_bytes, deadline_seconds=0, progress=None,
                 require_https=False, allow_host=None):  # fmt: skip
        if isinstance(self.answer, FetchError):
            raise self.answer
        with destination.open("xb") as out:
            out.write(self.answer)
        return Fetched(url, "video/mp4", b"", len(self.answer))


class Refresher:
    def request_refresh(self, folder=None, *, immediate=False):
        pass


class Filing:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        for name in ENV.values():
            (tmp_path / name).mkdir()
        (tmp_path / "config").mkdir()
        self.settings = Settings.from_env(
            {**ENV, "DATA_ROOT": str(tmp_path), "CONFIG_DIR": str(tmp_path / "config")}
        )
        self.db = Database.open(self.settings.database_path)
        self.fetcher = FakeFetcher()
        self.worker = DirectWorker(
            self.db, self.settings, self.fetcher, Refresher(),
            host_allowed=lambda source, host: host == "ctv-videos.daserste.de", min_free_bytes=1,
        )  # fmt: skip

    def run(self, **meta):
        values = {
            "source": "mediathekview",
            "item_id": "ABCDEFGH1234",
            "url": URL,
            "title": "Tatort",
            "target": "series",
            "season": 2026,
            "episode": 412,
            "episode_title": "Schattenkinder",
            "aired": "2026-04-12",
            "plot": "Ein Fall.",
        }
        values.update(meta)
        metadata = DirectJobMetadata(**values)
        job, _ = jobs.submit_job(
            self.db,
            JOB_TYPE,
            job_external_id(metadata.source, metadata.item_id),
            metadata.to_json(),
        )
        assert self.worker.run_one()
        return jobs.get_job(self.db, job.id)

    def tree(self, library="Serien"):
        root = self.tmp / library
        return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


@pytest.fixture
def filing(tmp_path):
    f = Filing(tmp_path)
    yield f
    f.db.close()


# --- the name ----------------------------------------------------------------------------------------


def test_the_episode_is_filed_with_season_year_and_a_four_digit_date_number(filing):
    job = filing.run()
    assert job.status == "done", job.error
    assert filing.tree() == [
        "Tatort/Season 2026/Tatort - S2026E0412 - Schattenkinder.mp4",
        "Tatort/Season 2026/Tatort - S2026E0412 - Schattenkinder.nfo",
    ]


def test_a_numbered_episode_keeps_the_two_digit_form_and_gets_its_title(filing):
    filing.run(season=26, episode=18, episode_title="Wenn die Pflicht ruft", item_id="NUMBERED0001")
    assert filing.tree() == [
        "Tatort/Season 26/Tatort - S26E18 - Wenn die Pflicht ruft.mp4",
        "Tatort/Season 26/Tatort - S26E18 - Wenn die Pflicht ruft.nfo",
    ]


def test_a_series_download_from_the_search_page_is_filed_as_before_without_an_nfo(filing):
    filing.run(
        season=1, episode=7, episode_title=None, aired=None, plot=None, item_id="PLAIN0000001"
    )
    assert filing.tree() == ["Tatort/Season 01/Tatort - S01E07.mp4"]


def test_a_title_that_would_not_fit_the_file_name_is_cut_and_the_download_is_not_lost(filing):
    job = filing.run(episode_title="ä" * 190, item_id="LONGNAME00001")
    assert job.status == "done", job.error
    names = [name for name in filing.tree() if name.endswith(".mp4")]
    assert len(names) == 1
    assert len(os.path.basename(names[0]).encode()) <= 255


def test_a_slash_or_control_character_in_an_episode_title_is_refused_by_the_job_data():
    for bad in ("../../etc/passwd", "a\\b", "line\nbreak"):
        with pytest.raises(ValueError, match=r"Must not contain"):
            DirectJobMetadata(
                source="s", item_id="i", url=URL, title="T", target="series", season=1, episode=1,
                episode_title=bad,
            )  # fmt: skip


def test_plan_series_without_a_title_is_what_it_always_was(tmp_path):
    source = tmp_path / "in" / "a.mp4"
    source.parent.mkdir()
    source.write_bytes(MP4)
    meta = SeriesMetadata(type="series", title="Show", season=[1], episode=2)
    plan = plan_series(meta, source, tmp_path / "lib", ignore_sample=True)
    assert [link.target.name for link in plan.links] == ["Show - S01E02.mp4"]
    titled = plan_series(
        meta, source, tmp_path / "lib", ignore_sample=True, episode_title="Titel", episode_width=4
    )
    assert [link.target.name for link in titled.links] == ["Show - S01E0002 - Titel.mp4"]


# --- the .nfo -----------------------------------------------------------------------------------------


def nfo_of(filing):
    (path,) = list((filing.tmp / "Serien").rglob("*.nfo"))
    return path


def test_the_nfo_next_to_the_file_says_title_date_numbers_and_plot(filing):
    filing.run()
    root = ElementTree.parse(nfo_of(filing)).getroot()
    assert {c.tag: c.text for c in root} == {
        "title": "Schattenkinder",
        "showtitle": "Tatort",
        "season": "2026",
        "episode": "412",
        "aired": "2026-04-12",
        "plot": "Ein Fall.",
    }


@pytest.mark.security
def test_a_hostile_title_and_plot_cannot_break_the_nfo_or_the_files(filing):
    hostile = '</title><evil/> & "quoted" <![CDATA[ x ]]> \x00 \x1b'
    # what the queue hands over: the title made safe as ONE name (slashes and controls replaced)
    job = filing.run(
        episode_title=sanitize_name(hostile, "episode"), plot=hostile, item_id="HOSTILE000001"
    )
    assert job.status == "done", job.error
    root = ElementTree.parse(nfo_of(filing)).getroot()  # still well-formed
    assert root.find("evil") is None
    assert root.find("title/evil") is None
    assert "<evil-" in root.findtext("title")  # the markup is text, not elements
    assert "<evil/>" in root.findtext("plot")
    assert "\x00" not in root.findtext("plot")
    assert all("/" not in os.path.basename(name) for name in filing.tree())


@pytest.mark.security
def test_the_nfo_has_the_permissions_of_the_video_and_no_temporary_file_is_left(filing):
    filing.run()
    video = next((filing.tmp / "Serien").rglob("*.mp4"))
    nfo = nfo_of(filing)
    assert stat.S_IMODE(nfo.stat().st_mode) == stat.S_IMODE(video.stat().st_mode)
    assert nfo.stat().st_uid == video.stat().st_uid
    assert [p.name for p in nfo.parent.iterdir() if p.name.startswith(".tmp-")] == []


@pytest.mark.security
def test_the_nfo_is_never_written_through_a_symlink_or_outside_the_library(
    filing, tmp_path, caplog
):
    outside = tmp_path / "outside.txt"
    outside.write_text("precious")
    folder = filing.tmp / "Serien" / "Tatort" / "Season 2026"
    folder.mkdir(parents=True)
    (folder / "Tatort - S2026E0412 - Schattenkinder.nfo").symlink_to(outside)
    job = filing.run()
    assert job.status == "done", job.error  # the video is filed, the nfo is skipped
    assert outside.read_text() == "precious"
    assert "episode .nfo not written" in caplog.text


def test_a_failing_nfo_never_fails_the_download(filing, monkeypatch, caplog):
    def boom(*args, **kwargs):
        raise OSError("disk says no")

    monkeypatch.setattr("ytp.direct_jobs.write_file", boom)
    job = filing.run()
    assert job.status == "done"
    assert filing.tree() == ["Tatort/Season 2026/Tatort - S2026E0412 - Schattenkinder.mp4"]


def test_write_file_replaces_atomically_and_copies_the_mode(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    video.chmod(0o640)
    target = tmp_path / "v.nfo"
    target.write_bytes(b"old")
    write_file(target, b"new", like=video)
    assert target.read_bytes() == b"new"
    assert stat.S_IMODE(target.stat().st_mode) == 0o640
    assert sorted(p.name for p in tmp_path.iterdir()) == ["v.mp4", "v.nfo"]


# --- what a failed download says about the item ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (FetchError("not_found", "x", status=404), "gone"),
        (FetchError("temporary", "x", status=503), "network"),
        (FetchError("network", "x"), "network"),
        (FetchError("blocked", "x"), None),
        (FetchError("bad_response", "x", status=403), None),
        (FetchError("too_large", "x"), None),
    ],
)
def test_a_failed_download_is_classified(error, kind):
    assert failure_kind(error) == kind


def test_a_depublished_item_fails_as_gone_and_a_wobble_as_network(filing):
    filing.fetcher.answer = FetchError("not_found", "x: not found (HTTP 404)", status=404)
    gone = filing.run(item_id="GONE00000001")
    assert (gone.status, gone.failure_kind) == ("failed", "gone")
    filing.fetcher.answer = FetchError("temporary", "x answered HTTP 503; try later", status=503)
    wobble = filing.run(item_id="WOBBLE000001")
    assert (wobble.status, wobble.failure_kind) == ("failed", "network")


# --- the label --------------------------------------------------------------------------------------------------------------


def test_the_job_list_names_the_episode(filing):
    job = filing.run()
    assert job_label(job) == "Direct - Tatort S2026E412 - Schattenkinder"
    plain = filing.run(
        season=1, episode=7, episode_title=None, aired=None, plot=None, item_id="PLAINLBL0001"
    )
    assert job_label(plain).startswith("Direct - Tatort S01E07")
    assert date(2026, 4, 12).isoformat() == "2026-04-12"
