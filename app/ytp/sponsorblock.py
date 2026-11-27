"""SponsorBlock for YouTube downloads (#152): mark the sponsor segments as chapters or cut them out.

yt-dlp does the work with three postprocessors: `SponsorBlock` looks the segments up,
`ModifyChapters` turns them into chapters or removes them, `FFmpegMetadata` writes the chapters
into the file. This module only decides WHICH of them run and makes them harmless to the download:

* **Privacy.** The lookup is `SponsorBlockPP._download_json`, which calls the `urlopen` of the
  SAME `YoutubeDL` object that downloads the video, so it goes through the same proxy
  (`YTDLP_PROXY`, the VPN): there is no second HTTP client and no fallback to a direct request.
  yt-dlp asks the service by the first 4 hex characters of `sha256(video id)` and filters the
  answer itself: the service never sees the video id. The address is the constant `API`, not a
  setting. `tests/unit/test_sponsorblock.py` proves the proxy use and the hash prefix with real
  sockets.
* **Failure is harmless.** yt-dlp raises when the service cannot be reached, which would fail the
  whole job; the guarded subclasses below log one line and go on without SponsorBlock. A cut that
  fails keeps the downloaded file exactly as it was (yt-dlp writes the cut to a new file and
  renames only when it worked; the guard also puts the original back if the renaming itself broke
  half-way).
* **Remove is a stream copy** (no re-encode): cheap, but the cuts land on keyframes, a few seconds
  of slack at each end. `force_keyframes` would re-encode the whole video and is never used.
* The names of yt-dlp's classes and methods used here are pinned by
  `test_sponsorblock_ytdlp_pins.py`: an update that moves them fails the build instead of
  silently dropping a guard.
"""

from __future__ import annotations

import functools
import logging
import os
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

API = (
    "https://sponsor.ajay.app"  # yt-dlp's default address; a constant on purpose (docs/youtube.md)
)
MODES = ("off", "mark", "remove")
DEFAULT_MODE = "mark"
# The categories (https://wiki.sponsor.ajay.app/w/Types) the settings offer: three by default, four
# optional.
DEFAULT_CATEGORIES = ("sponsor", "selfpromo", "interaction")
OPTIONAL_CATEGORIES = ("intro", "outro", "preview", "filler")
CATEGORIES = DEFAULT_CATEGORIES + OPTIONAL_CATEGORIES
DETAIL_MODE = "sponsorblock must be one of " + ", ".join(MODES)
DETAIL_CATEGORIES = "sponsorblock categories must be some of " + ", ".join(CATEGORIES)


def valid_mode(value: object) -> bool:
    return isinstance(value, str) and value in MODES


def normalise_categories(value: object) -> tuple[str, ...] | None:
    """The categories in the fixed order without repeats; None if `value` is not a list of known
    ones. An empty list is valid (nothing is looked for)."""
    if not isinstance(value, (list, tuple)) or not all(isinstance(item, str) for item in value):
        return None
    if any(item not in CATEGORIES for item in value):
        return None
    return tuple(name for name in CATEGORIES if name in value)


# The right to choose is the one of the resolution (#47, #65).
NOT_ALLOWED = "you may not choose the SponsorBlock mode; your account uses the server default"


class NotAllowed(Exception):
    """The account may not choose a SponsorBlock mode and asked for a different one."""


def for_download(*, allowed: bool, chosen: str | None, server_default: str) -> str | None:
    """The mode to store in a job; None means "the server default at the time it runs".

    A choice is used only when the account may choose (or when it is the server default anyway:
    sending the same value changes nothing); otherwise `NotAllowed` says why the request is refused
    instead of silently ignoring the value. Same shape as `resolution.for_download`."""
    if chosen is None:
        return None
    if allowed:
        return chosen
    if chosen != server_default:
        raise NotAllowed(NOT_ALLOWED)
    return None


@dataclass(frozen=True)
class Plan:
    """What one download does about SponsorBlock: `mode` is "mark" or "remove" (Off has no plan)."""

    mode: str
    categories: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {"mode": self.mode, "categories": list(self.categories), "api": API}


def plan_for(mode: str, categories: tuple[str, ...] | list[str]) -> Plan | None:
    """The plan for a mode; None for Off and for a list without categories (nothing to look for)."""
    if mode not in ("mark", "remove") or not categories:
        return None
    return Plan(mode, tuple(categories))


# ---------------------------------------------------------------------- guarded yt-dlp parts


@dataclass
class Outcome:
    """What the guarded parts saw while one download ran (read afterwards for the summary)."""

    segments: int = 0
    cut: bool = False
    lookup_failed: bool = False
    cut_failed: bool = False


@functools.cache
def _classes() -> tuple[type, type, type]:
    """The three guarded postprocessor classes (built once; yt-dlp is imported only when needed)."""
    from yt_dlp.postprocessor.ffmpeg import FFmpegMetadataPP
    from yt_dlp.postprocessor.modify_chapters import ModifyChaptersPP
    from yt_dlp.postprocessor.sponsorblock import SponsorBlockPP

    class GuardedSponsorBlockPP(SponsorBlockPP):
        """The lookup; anything that goes wrong means "no segments", never a failed job."""

        outcome: Outcome

        def run(self, info: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
            try:
                files, info = super().run(info)
            except (
                Exception
            ) as exc:  # network, proxy, bad JSON, a changed API: none may fail the job
                logger.info(
                    "SponsorBlock is not available (%s), the download goes on without it",
                    type(exc).__name__,
                    extra={"video_id": info.get("id")},
                )
                self.outcome.lookup_failed = True
                info["sponsorblock_chapters"] = []
                return [], info
            self.outcome.segments = len(info.get("sponsorblock_chapters") or [])
            return files, info

    class GuardedModifyChaptersPP(ModifyChaptersPP):
        """The chapters / the cut; a failure keeps the downloaded file as it is."""

        outcome: Outcome

        def run(self, info: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
            path = info.get("filepath")
            before = {key: info.get(key) for key in ("chapters", "duration")}
            try:
                files, info = super().run(info)
            except Exception as exc:
                logger.warning(
                    "SponsorBlock could not change the video (%s), it is kept as downloaded",
                    type(exc).__name__,
                    extra={"video_id": info.get("id")},
                )
                self.outcome.cut_failed = True
                _put_the_original_back(path)
                for key, value in before.items():  # yt-dlp changed them before it cut
                    info[key] = value
                return [], info
            self.outcome.cut = bool(files)  # the uncut original is what is left to delete
            return files, info

    class GuardedMetadataPP(FFmpegMetadataPP):
        """Writes the chapters into the file; it is replaced only when ffmpeg succeeded."""

        def run(self, info: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
            try:
                return super().run(info)
            except Exception as exc:
                logger.warning(
                    "the chapters could not be written into the video (%s), it is kept as it is",
                    type(exc).__name__,
                    extra={"video_id": info.get("id")},
                )
                return [], info

    return GuardedSponsorBlockPP, GuardedModifyChaptersPP, GuardedMetadataPP


def _put_the_original_back(path: object) -> None:
    """After a failed cut: yt-dlp moves the original to `<name>.uncut.<ext>` and then the cut into
    its place. If the second move failed, the original sits under the other name: move it back."""
    if not isinstance(path, str):
        return
    from yt_dlp.utils import prepend_extension

    uncut = prepend_extension(path, "uncut")
    try:
        if not os.path.exists(path) and os.path.exists(uncut):
            os.replace(uncut, path)
    except OSError:
        logger.exception("the original video could not be put back", extra={"file": path})


def register(ydl: Any, plan: Plan) -> Outcome:
    """Add the postprocessors of `plan` to this `YoutubeDL` (the one that carries the proxy)."""
    sponsor_pp, chapters_pp, metadata_pp = _classes()
    outcome = Outcome()
    lookup = sponsor_pp(ydl, categories=list(plan.categories), api=API)
    lookup.outcome = outcome
    # The segments are looked up right after the filters, before anything is downloaded.
    ydl.add_post_processor(lookup, when="after_filter")
    modify = chapters_pp(
        ydl,
        remove_sponsor_segments=list(plan.categories) if plan.mode == "remove" else None,
        force_keyframes=False,  # re-encoding the whole video is never worth it here
    )
    modify.outcome = outcome
    ydl.add_post_processor(modify, when="post_process")
    # Only the chapters: our own tags and `.info.json` stay ours.
    metadata = metadata_pp(ydl, add_metadata=False, add_chapters=True, add_infojson=False)
    ydl.add_post_processor(metadata, when="post_process")
    return outcome
