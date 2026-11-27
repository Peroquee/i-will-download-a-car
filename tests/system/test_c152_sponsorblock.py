"""SponsorBlock against a real video with known segments, inside the real app image (issue #152).
Needs Docker AND internet, and a video id that SponsorBlock knows segments of:

    YTP_NETWORK_TESTS=1 YTP_SPONSORBLOCK_VIDEO=<11 characters> make test-system
    (optional: YTDLP_PROXY=http://gluetun:8888 for the VPN route, as on the app VM)

Builds app/Dockerfile (so the real ffmpeg is in the image), downloads the video at the lowest quality
twice, once in Mark and once in Remove mode, and checks what the unit tests (which fake yt-dlp and
ffmpeg) cannot: Mark gives chapters named "[SponsorBlock]: ..." and the same duration, Remove gives a
SHORTER file, and the lookup works through the proxy that is given. It also prints what Remove costs
(wall time and CPU seconds of the cut): that is the number for docs/youtube.md on the machine it ran
on. Run it on the app VM to see its real cost. Nothing is written outside a temporary folder.
"""

# ruff: noqa: E501

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator

import pytest

from tests.helpers import docker
from tests.helpers.compose_cli import REPO_ROOT

VIDEO = os.environ.get("YTP_SPONSORBLOCK_VIDEO", "")

pytestmark = [
    pytest.mark.docker,
    pytest.mark.network,
    pytest.mark.slow,
    pytest.mark.skipif(
        os.environ.get("YTP_NETWORK_TESTS") != "1" or not re.fullmatch(r"[\w-]{11}", VIDEO),
        reason="set YTP_NETWORK_TESTS=1 and YTP_SPONSORBLOCK_VIDEO=<a video id with sponsor segments>",
    ),
]

SCRIPT = """
import json, os, resource, subprocess, time
from pathlib import Path
from ytp import sponsorblock
from ytp.youtube import parse_video_url
from ytp.youtube_download import YoutubeDownloader

VIDEO = os.environ["VIDEO"]
CATEGORIES = tuple(sponsorblock.CATEGORIES)
ref = parse_video_url("https://www.youtube.com/watch?v=" + VIDEO)


def probe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_chapters", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout
    data = json.loads(out)
    return {
        "duration": float(data["format"]["duration"]),
        "chapters": [c.get("tags", {}).get("title", "") for c in data.get("chapters", [])],
    }


def cpu():
    own, children = resource.getrusage(resource.RUSAGE_SELF), resource.getrusage(resource.RUSAGE_CHILDREN)
    return own.ru_utime + own.ru_stime + children.ru_utime + children.ru_stime


results = {}
for mode in ("mark", "remove"):
    downloader = YoutubeDownloader(
        max_height=144,
        min_free_bytes=0,
        proxy=os.environ.get("YTDLP_PROXY", ""),
        sponsorblock_source=lambda mode=mode: (mode, CATEGORIES),
    )
    started, cpu_before = time.monotonic(), cpu()
    done = downloader.download(ref, Path("/data/work-" + mode))
    results[mode] = {
        **probe(done.video),
        "info": done.info.get("sponsorblock"),
        "seconds": round(time.monotonic() - started, 1),
        "cpu_seconds": round(cpu() - cpu_before, 1),
        "size": done.video.stat().st_size,
    }
print("RESULT " + json.dumps(results))
"""


@pytest.fixture(scope="module")
def image() -> Iterator[str]:
    tag = docker.unique_name("app-sponsorblock")
    built = docker.run(["build", "-t", tag, str(REPO_ROOT / "app")], timeout=1800)
    assert built.returncode == 0, built.stdout + built.stderr
    yield tag
    docker.run(["rmi", "-f", tag])


def test_mark_gives_chapters_and_remove_a_shorter_file(image, tmp_path, capsys):
    data = tmp_path / "data"
    data.mkdir()
    data.chmod(0o777)
    env = ["-e", f"VIDEO={VIDEO}"]
    if os.environ.get("YTDLP_PROXY"):
        env += ["-e", f"YTDLP_PROXY={os.environ['YTDLP_PROXY']}"]
    result = docker.run(
        [
            "run",
            "--rm",
            "--user",
            "4321:4321",
            "-v",
            f"{data}:/data",
            *env,
            image,
            "python",
            "-c",
            SCRIPT,
        ],
        timeout=1800,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    line = next(row for row in result.stdout.splitlines() if row.startswith("RESULT "))
    got = json.loads(line.removeprefix("RESULT "))
    mark, remove = got["mark"], got["remove"]
    assert mark["info"]["segments"] > 0, (
        "SponsorBlock knows no segment of this video: choose another"
    )
    assert mark["info"]["unavailable"] is False
    assert any(title.startswith("[SponsorBlock]") for title in mark["chapters"]), mark["chapters"]
    assert remove["info"]["cut"] is True
    assert remove["duration"] < mark["duration"] - 1, (mark["duration"], remove["duration"])
    with capsys.disabled():
        print(
            f"\nSponsorBlock on this machine: mark {mark['seconds']} s, remove {remove['seconds']} s, "
            f"CPU {remove['cpu_seconds']} s ({remove['size']} bytes): {got}"
        )
