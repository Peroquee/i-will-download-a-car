"""The file organizer (issue #16): finished downloads become entries in the media library.

For a finished torrent it builds the target paths from the job's stored metadata (#14), links
the wanted files into the library folder of the media type and asks Jellyfin (#11) to look.

    movies      Filme/Title (2008)/Title (2008).mkv            (+ subtitles next to it)
    movies,     Filme/Each Film (Year)/Each Film (Year).mkv    (a package, #84: every video file
    package     gets its own folder, named from its file name)
    series      Serien/Title/Season 03/Title - S03E07.mkv       (a pack: every episode by its
                                                                 number in the file name)
    audiobooks  Hörbücher/Author/Title/<the audio files as they are>
    music       Musik/Artist/Album/<the audio files as they are>

The library folders are the MEDIA_DIR_* settings, directly under /data (docs/host-setup.md).

* **Hardlink, never move.** The library gets a hard link: one file on disk, two names. The torrent
  keeps seeding from its original path, which is never touched, renamed or deleted. Only when the
  two folders are on different filesystems (EXDEV) the file is copied instead. Any other failure
  is an error, not a silent copy that would double the disk usage.
* **Repeatable.** The reconciler (#15) may run an organization again (after a crash). A target
  that is already the same file is fine; a target that is a DIFFERENT file is never overwritten
  (the file is skipped and the job still succeeds if something else was linked; if nothing at all
  could be linked it fails and says why).
* **Junk is left out:** `.nfo`/`.txt`/`.url`/checksums and the like, sample files, screenshot
  folders, and for video types everything that is not a video or a subtitle.
* **Untrusted input.** The torrent chooses its own file names. Symlinks are never followed, the
  source must lie under `downloads/`, every target under its library folder, and every name goes
  through `safe_path_component` (the one function that decides what may be a folder name; also
  used for the metadata). A file whose name cannot pass is skipped with a note.

Problems a person can fix raise `OrganizeError` (the reconciler stores its text on the job).
"""

from __future__ import annotations

import errno
import logging
import os
import re
import statistics
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import ValidationError
from pydantic_core import PydanticCustomError

from .clients.jellyfin import LibraryRefresher
from .clients.qbittorrent import Torrent
from .config import Settings
from .fileplace import place_file
from .jobs import Job
from .metadata import (
    AudiobookMetadata,
    MovieMetadata,
    MusicMetadata,
    SeriesMetadata,
    parse_metadata,
    safe_path_component,
)
from .reconciler import OrganizeError

logger = logging.getLogger(__name__)

VIDEO_EXTENSIONS = frozenset(
    {".mkv", ".mp4", ".avi", ".mov", ".m4v", ".wmv", ".mpg", ".mpeg", ".ts", ".m2ts", ".webm"}
)
SUBTITLE_EXTENSIONS = frozenset({".srt", ".ass", ".ssa", ".sub", ".idx", ".vtt"})
AUDIO_EXTENSIONS = frozenset(
    {".mp3", ".m4b", ".m4a", ".flac", ".ogg", ".opus", ".aac", ".wav", ".wma", ".ape"}
)
COVER_NAMES = frozenset({"cover", "folder", "front", "albumart"})
COVER_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png"})
JUNK_DIRECTORIES = frozenset(
    {"sample", "samples", "screens", "screen", "screenshots", "screenshot", "proof", "proofs"}
)
MAX_NAME_BYTES = 255  # what ext4 and ZFS allow for one name

_SAMPLE_WORD = re.compile(r"(^|[^a-z0-9])sample([^a-z0-9]|$)", re.IGNORECASE)
# A package (#84) is a torrent with several films. Extras and trailers are left out by name;
# anything much smaller than the largest video is treated as one too.
_PACKAGE_EXTRA = re.compile(
    r"(^|[^a-z0-9])(sample|samples|trailer|trailers|teaser|teasers|extra|extras|featurette|"
    r"featurettes|bloopers|outtakes|making[ ._-]?of|"
    r"behind[ ._-]?the[ ._-]?scenes|deleted[ ._-]?scenes)([^a-z0-9]|$)",
    re.IGNORECASE,
)
# Release tags that are not part of a film's title, e.g. "The.Matrix.1999.1080p.BluRay.x264".
_RELEASE_TAG = re.compile(
    r"\b("
    r"\d{3,4}p|4k|uhd|hdr10|hdr|dv|sdr|"
    r"blu-?ray|bdrip|brrip|web-?dl|webrip|web|hdtv|dvdrip|dvd|remux|hdcam|cam|"
    r"x264|x265|h\.?264|h\.?265|hevc|avc|xvid|divx|av1|vp9|"
    r"(?:aac|ac3|eac3|ddp?|dts)(?:[ .-]?hd)?(?:[ .-]?ma)?[ .-]?\d[ .-]?\d|"
    r"aac|ac3|eac3|dts(-hd)?|truehd|atmos|ddp?|flac|mp3|opus|"
    r"10bit|8bit|proper|repack|extended|unrated|remastered|multi|dual|dubbed|"
    r"german|deutsch|eng|english|subs|subbed"
    r")\b",
    re.IGNORECASE,
)
_MOVIE_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
PACKAGE_MIN_SHARE = 0.10  # a video below 10% of the largest is an extra, not a film
_SXXEYY = re.compile(r"(?<![A-Za-z0-9])[Ss](\d{1,4})[ ._-]*[Ee](\d{1,4})((?:[ ._-]*[Ee-]\d{1,4})*)")
_NXNN = re.compile(r"(?<![A-Za-z0-9])(\d{1,2})x(\d{2,3})(?![A-Za-z0-9])")
_EPISODE_ONLY = re.compile(r"(?<![A-Za-z])[Ee](?:p|pisode)?[ ._-]?(\d{1,4})(?![A-Za-z0-9])")
_SEASON_DIR = re.compile(r"^(?:season|staffel|s)[ ._-]*(\d{1,4})$", re.IGNORECASE)


@dataclass(frozen=True)
class Link:
    source: Path
    target: Path
    # A link into another library than the job's own (a film found in a series pack, #161):
    # `root` is that library, `movie` the `Title (Year)` of its video file (not its subtitles).
    root: Path | None = None
    movie: str | None = None


@dataclass
class Plan:
    links: list[Link] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # human-readable notes


# Looks up (title, year or None) at TMDb: (official title, year), or None without a confident match.
MovieLookup = Callable[[str, int | None], tuple[str, int] | None]


@dataclass
class OrganizeResult:
    linked: int = 0
    copied: int = 0
    already_there: int = 0
    conflicts: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    movies: list[str] = field(default_factory=list)  # films filed into the movie library (#161)


# ------------------------------------------------------------------ names and files


def _component(name: str) -> str | None:
    """A file or folder name from a torrent made safe, or None if it cannot be."""
    try:
        cleaned = safe_path_component(name)
    except PydanticCustomError:
        return None
    return cleaned if len(cleaned.encode()) <= MAX_NAME_BYTES else None


def _is_sample(path: Path, root: Path) -> bool:
    relative = path.relative_to(root) if path.is_relative_to(root) else Path(path.name)
    if any(part.lower() in JUNK_DIRECTORIES for part in relative.parts[:-1]):
        return True
    return bool(_SAMPLE_WORD.search(path.stem))


def _walk_failed(error: OSError) -> None:
    """A folder that cannot be read must fail the job, not silently shrink the plan (#69)."""
    raise OrganizeError(
        f"cannot read the folder {error.filename}: {error.strerror or error}"
    ) from error


def _walk_files(root: Path) -> list[Path]:
    """Regular files below `root` (or `root` itself if it is one); symlinks are never followed."""
    if root.is_symlink():
        raise OrganizeError(f"{root} is a symbolic link; refusing to read through it")
    if root.is_file():
        return [root]
    files: list[Path] = []
    for directory, subdirs, names in os.walk(root, followlinks=False, onerror=_walk_failed):
        subdirs[:] = sorted(d for d in subdirs if not os.path.islink(os.path.join(directory, d)))
        for name in sorted(names):
            path = Path(directory) / name
            if path.is_symlink() or not path.is_file():
                continue
            files.append(path)
    return files


def _size(path: Path) -> int:
    return path.stat().st_size


# ------------------------------------------------------------------ the planners


def _strip_release_tags(text: str) -> str:
    """Remove the usual release tags from a file-name title (#84)."""
    cleaned = _RELEASE_TAG.sub(" ", text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -:.,()[]{}")
    # A trailing "-GROUP" (all caps, or letters with digits) is a release group, not the title.
    match = re.match(r"^(.*\S)\s*-\s*([A-Za-z0-9]{2,20})$", cleaned)
    if match and (match[2].isupper() or any(ch.isdigit() for ch in match[2])):
        cleaned = match[1].strip()
    return cleaned


def movie_name_from_file(path: Path) -> str | None:
    """The Jellyfin name `Title (Year)` from a film file name, or None if it cannot be a name.

    The year is the LAST 19xx/20xx number (a title may itself begin with a year, like "2012" or
    "1917"); the title is what comes before it, with release tags removed. A file without a
    year keeps its cleaned name, as the issue asks.
    """
    stem = unicodedata.normalize("NFC", path.stem)
    text = re.sub(r"\[[^\]]*\]", " ", stem)  # "[1080p]" is never part of a title
    text = re.sub(r"[._]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    matches = list(_MOVIE_YEAR.finditer(text))
    year = int(matches[-1][1]) if matches else None
    title_text = text[: matches[-1].start()] if matches else text
    title_text = _strip_release_tags(title_text)
    title_text = re.sub(r"^[\s\-:.,()\[\]{}]+|[\s\-:.,()\[\]{}]+$", "", title_text)
    if not title_text:  # a name made only of tags: fall back to the cleaned file name
        title_text = _strip_release_tags(re.sub(r"[._]+", " ", stem))
    title = _component(title_text)
    if title is None:
        return None
    return f"{title} ({year})" if year else title


def _is_package_extra(path: Path, root: Path) -> bool:
    """A sample, trailer, featurette or an obvious extra in a multi-film package (#84)."""
    return _is_sample(path, root) or bool(_PACKAGE_EXTRA.search(path.stem))


def plan_movie_package(root: Path, library: Path) -> Plan:
    """A torrent that holds several films: each video file gets its own folder (#84).

    Names come from the file names (`Title (Year)/Title (Year).ext`); subtitles next to a film
    come with it. Samples, extras and trailers are left out by name, and a video much smaller
    than the largest one is treated as an extra too. Without a year the cleaned file name is
    used, so nothing is guessed.
    """
    plan = Plan()
    files = _walk_files(root)
    videos: list[Path] = []
    for path in files:
        if path.suffix.lower() not in VIDEO_EXTENSIONS:
            continue
        if _is_package_extra(path, root):
            plan.skipped.append(f"{path.name}: sample, extra or trailer")
            continue
        videos.append(path)
    if not videos:
        raise OrganizeError("no video file found in the torrent")
    largest = max(_size(path) for path in videos)
    named: list[tuple[Path, str]] = []
    for video in videos:
        if len(videos) > 1 and _size(video) < largest * PACKAGE_MIN_SHARE:
            plan.skipped.append(f"{video.name}: too small to be a film in this package")
            continue
        name = movie_name_from_file(video)
        if name is None:
            plan.skipped.append(f"{video.name}: name cannot be used as a file name here")
            continue
        if len(name.encode()) > MAX_NAME_BYTES:
            plan.skipped.append(f"{video.name}: the name is too long for a folder")
            continue
        named.append((video, name))
    if not named:
        raise OrganizeError("no film could be named from the file names in this package")

    targets: set[Path] = set()
    for video, name in named:
        target = library / name / f"{name}{video.suffix.lower()}"
        if target in targets:
            plan.skipped.append(f"{video.name}: another file already names this film")
            continue
        targets.add(target)
        plan.links.append(Link(video, target))
        for subtitle in files:
            if subtitle.suffix.lower() not in SUBTITLE_EXTENSIONS or _is_sample(subtitle, root):
                continue
            if subtitle.parent != video.parent or not subtitle.stem.casefold().startswith(
                video.stem.casefold()
            ):
                continue
            suffix = subtitle.name[len(video.stem) :]
            subtitle_target = library / name / f"{name}{suffix}"
            if subtitle_target in targets:
                continue
            targets.add(subtitle_target)
            plan.links.append(Link(subtitle, subtitle_target))
    return plan


_FILM_WORD = re.compile(r"(^|[^a-z0-9])(movie|film|spielfilm)([^a-z0-9]|$)", re.IGNORECASE)
FILM_SIZE_FACTOR = 1.5  # a film is about twice an episode: >= 1.5x the median episode size


def _looks_like_film(video: Path, episode_sizes: list[int]) -> bool:
    """A video of a series pack without an episode number that is probably a film (#161).

    A year or the word movie/film in the name, or a size well above the episodes' (about 60
    minutes against 45). Nothing else: a small unnamed file stays an unnamed file.
    """
    if _MOVIE_YEAR.search(video.stem) or _FILM_WORD.search(video.stem):
        return True
    if not episode_sizes:
        return False
    return _size(video) >= FILM_SIZE_FACTOR * statistics.median(episode_sizes)


def _movie_name_in_pack(video: Path, series_title: str, lookup: MovieLookup | None) -> str | None:
    """`Title (Year)` for a film found in a series pack.

    The file name first; when it has no year, TMDb is asked (the cleaned file name, then the
    series title with it). Without a confident hit the cleaned file name is used: nothing is
    guessed.
    """
    name = movie_name_from_file(video)
    if name is None or re.search(r" \((?:19|20)\d{2}\)$", name) or lookup is None:
        return name
    for query in dict.fromkeys((name, f"{series_title} {name}")):
        try:
            hit = lookup(query, None)
        except Exception:  # a lookup must never fail the filing
            logger.warning("organizer: movie lookup failed, using the file name")
            return name
        if hit:
            found = _component(f"{hit[0]} ({hit[1]})")
            if found:
                return found
    return name


def plan_movie(
    meta: MovieMetadata, root: Path, library: Path, *, ignore_sample: bool = False
) -> Plan:
    name = f"{meta.title} ({meta.year})"
    folder = library / name
    plan = Plan()
    files = _walk_files(root)
    videos = [
        p
        for p in files
        if p.suffix.lower() in VIDEO_EXTENSIONS and (ignore_sample or not _is_sample(p, root))
    ]
    if not videos:
        raise OrganizeError("no video file found in the torrent")
    main = max(videos, key=_size)
    for extra in videos:
        if extra != main:
            plan.skipped.append(f"{extra.name}: extra video file (only the largest is used)")
    plan.links.append(Link(main, folder / f"{name}{main.suffix.lower()}"))
    stem = main.stem.casefold()
    for path in files:
        if path.suffix.lower() not in SUBTITLE_EXTENSIONS or (
            not ignore_sample and _is_sample(path, root)
        ):
            continue
        # "Movie.2008.de.srt" next to "Movie.2008.mkv": keep ".de.srt" after the new name.
        if path.stem.casefold().startswith(stem) and len(path.stem) > len(stem):
            suffix = path.name[len(main.stem) :]
        else:
            suffix = path.suffix.lower()
        plan.links.append(Link(path, folder / f"{name}{suffix}"))
    return plan


def parse_episode(
    path: Path, root: Path, default_season: int | None
) -> tuple[int, list[int]] | None:
    """(season, [episode numbers]) from a file's name or its folders, or None.

    `default_season` is the single season of an old/single-season job; None means a multi-season
    job, where an episode-only name without a season folder cannot name a season (#52).
    """
    stem = path.stem
    match = _SXXEYY.search(stem)
    if match:
        episodes = [int(match[2])] + [int(n) for n in re.findall(r"\d{1,4}", match[3] or "")]
        return int(match[1]), sorted(set(episodes))
    match = _NXNN.search(stem)
    if match:
        return int(match[1]), [int(match[2])]
    match = _EPISODE_ONLY.search(stem)
    if match:
        season = default_season
        for part in reversed(path.relative_to(root).parts[:-1] if path != root else ()):
            folder = _SEASON_DIR.match(part.strip())
            if folder:
                season = int(folder[1])
                break
        if season is None:
            return None
        return season, [int(match[1])]
    return None


def _episode_label(season: int, episodes: list[int], width: int = 2) -> str:
    label = f"S{season:02d}E{episodes[0]:0{width}d}"
    if len(episodes) > 1:
        label += f"-E{episodes[-1]:0{width}d}"
    return label


def plan_series(
    meta: SeriesMetadata,
    root: Path,
    library: Path,
    *,
    ignore_sample: bool = False,
    episode_title: str | None = None,
    episode_width: int = 2,
    movie_library: Path | None = None,
    movie_lookup: MovieLookup | None = None,
) -> Plan:
    """Series/<title>/Season NN/<title> - SNNEMM.ext for every episode found.

    `episode_title` (one episode only, a Mediathek download #154) is put at the end of the file
    name: `<title> - SNNEMM - <episode_title>.ext`. `episode_width` is how many digits the
    episode number has at least (4 for a date-based number such as E0412).

    A video without an episode number that looks like a film (#161) goes to `movie_library` as
    `Title (Year)/Title (Year).ext` (with its subtitles) instead of failing the pack.
    """
    plan = Plan()
    show = library / meta.title
    files = _walk_files(root)
    videos = [
        p
        for p in files
        if p.suffix.lower() in VIDEO_EXTENSIONS and (ignore_sample or not _is_sample(p, root))
    ]
    if not videos:
        raise OrganizeError("no video file found in the torrent")
    subtitles: dict[Path, list[Path]] = {}
    for path in files:
        if path.suffix.lower() in SUBTITLE_EXTENSIONS:
            subtitles.setdefault(path.parent, []).append(path)

    seasons = meta.seasons
    multi = len(seasons) > 1
    chosen: dict[tuple[int, int], Path] = {}  # (season, first episode) -> source
    labels: dict[Path, tuple[int, list[int]]] = {}
    if meta.episode is not None and not multi:
        main = max(videos, key=_size)
        labels[main] = (seasons[0], [meta.episode])
        chosen[(seasons[0], meta.episode)] = main
        for extra in videos:
            if extra != main:
                plan.skipped.append(f"{extra.name}: extra video file (only the largest is used)")
    else:
        unnumbered: list[Path] = []
        for video in videos:
            parsed = parse_episode(video, root, None if multi else seasons[0])
            if parsed is None:
                unnumbered.append(video)
                continue
            key = (parsed[0], parsed[1][0])
            if key in chosen:  # two files for one episode (a repack): keep the larger
                if _size(video) <= _size(chosen[key]):
                    plan.skipped.append(f"{video.name}: another file already covers this episode")
                    continue
                plan.skipped.append(f"{chosen[key].name}: another file already covers this episode")
                del labels[chosen[key]]
            chosen[key] = video
            labels[video] = parsed
        episode_sizes = [_size(v) for v in labels]
        films: list[Path] = []
        for video in unnumbered:
            if (
                movie_library is not None
                and not _is_package_extra(video, root)
                and _looks_like_film(video, episode_sizes)
            ):
                films.append(video)
            elif multi:
                # Never guess a season for a multi-season pack: a file without its own
                # season (S03E07 or a Season folder) cannot be filed correctly.
                raise OrganizeError(
                    "could not find episode numbers (like S03E07) in the file name "
                    f"{video.name}; a multi-season pack must name each file's season"
                )
            else:
                plan.skipped.append(f"{video.name}: no episode number in the name")
        if films:
            assert movie_library is not None
            _plan_films(plan, films, files, root, movie_library, meta.title, movie_lookup)
        # A file whose season is not in `seasons` is kept too: packs often carry extras (#52).
        if not labels and not films:
            raise OrganizeError(
                "could not find episode numbers (like S03E07) in the file names of this season pack"
            )
    for video, (season, episodes) in labels.items():
        label = _episode_label(season, episodes, episode_width)
        folder = show / f"Season {season:02d}"
        stem = f"{meta.title} - {label}"
        if episode_title and len(labels) == 1:
            stem = f"{stem} - {episode_title}"
        plan.links.append(Link(video, folder / f"{stem}{video.suffix.lower()}"))
        for sub in subtitles.get(video.parent, []):
            if sub.stem.casefold().startswith(video.stem.casefold()):
                plan.links.append(Link(sub, folder / f"{stem}{sub.name[len(video.stem) :]}"))
    return plan


def _plan_films(
    plan: Plan,
    films: list[Path],
    files: list[Path],
    root: Path,
    library: Path,
    series_title: str,
    lookup: MovieLookup | None,
) -> None:
    targets: set[Path] = set()
    for video in films:
        name = _movie_name_in_pack(video, series_title, lookup)
        if name is None or len(name.encode()) > MAX_NAME_BYTES:
            plan.skipped.append(f"{video.name}: name cannot be used as a film folder here")
            continue
        target = library / name / f"{name}{video.suffix.lower()}"
        if target in targets:
            plan.skipped.append(f"{video.name}: another file already names this film")
            continue
        targets.add(target)
        plan.links.append(Link(video, target, root=library, movie=name))
        for sub in files:
            if (
                sub.suffix.lower() in SUBTITLE_EXTENSIONS
                and not _is_sample(sub, root)
                and sub.parent == video.parent
                and sub.stem.casefold().startswith(video.stem.casefold())
            ):
                plan.links.append(
                    Link(sub, library / name / f"{name}{sub.name[len(video.stem) :]}", root=library)
                )


def plan_audio(
    artist_or_author: str, title: str, root: Path, library: Path, *, ignore_sample: bool = False
) -> Plan:
    """Audiobooks and music: Library/<who>/<what>/ with the files as the torrent has them."""
    plan = Plan()
    base = library / artist_or_author / title
    for path in _walk_files(root):
        relative = path.relative_to(root) if root.is_dir() else Path(path.name)
        suffix = path.suffix.lower()
        wanted = suffix in AUDIO_EXTENSIONS or (
            suffix in COVER_EXTENSIONS and path.stem.casefold() in COVER_NAMES
        )
        if not wanted or (not ignore_sample and _is_sample(path, root)):
            continue
        parts = [_component(part) for part in relative.parts]
        if None in parts or any(part.casefold() in JUNK_DIRECTORIES for part in parts[:-1]):  # type: ignore[union-attr]
            plan.skipped.append(f"{relative}: name cannot be used as a file name here")
            continue
        plan.links.append(Link(path, base.joinpath(*parts)))  # type: ignore[arg-type]
    if not any(link.source.suffix.lower() in AUDIO_EXTENSIONS for link in plan.links):
        raise OrganizeError("no audio file found in the torrent")
    return plan


# ------------------------------------------------------------------ doing it


def result_note(result: OrganizeResult) -> str | None:
    """A short line for a job that is `done` although not every file was filed (#69).

    `None` when everything was linked. The note says how many files were left out and gives
    the first reason, so "1 of 10 episodes" is visible in the job list instead of only in the
    log.
    """
    problems = len(result.skipped) + len(result.conflicts)
    movies = _movies_note(result)
    if not problems:
        return movies
    note = _problems_note(result, problems)
    return f"{movies}; {note}" if movies else note


def _movies_note(result: OrganizeResult) -> str | None:
    if not result.movies:
        return None
    if len(result.movies) == 1:
        return f"1 movie filed to {result.movies[0]}"
    return f"{len(result.movies)} movies filed, e.g. {result.movies[0]}"


def _problems_note(result: OrganizeResult, problems: int) -> str:
    total = result.linked + result.copied + result.already_there + problems
    if not result.conflicts:
        return f"{problems} of {total} files skipped: {result.skipped[0]}"
    if not result.skipped:
        return (
            f"{problems} of {total} files already in the library with other content, "
            f"not overwritten: {result.conflicts[0]}"
        )
    return (
        f"{problems} of {total} files not filed: {len(result.skipped)} skipped "
        f"({result.skipped[0]}); {len(result.conflicts)} already in the library "
        f"with other content ({result.conflicts[0]})"
    )


def execute(plan: Plan, library: Path, downloads: Path) -> OrganizeResult:
    result = OrganizeResult(skipped=list(plan.skipped))
    library_root = library.resolve()
    downloads_root = downloads.resolve()
    for link in plan.links:
        source, target = link.source, link.target
        link_library = link.root if link.root is not None else library
        prefix = f"{link_library.name}/" if link.root is not None else ""
        link_root = library_root if link.root is None else link.root.resolve()
        # Belt and braces: the planners only produce these, but a mistake there must not become
        # a file outside the library, or a link to something outside downloads/.
        if not source.resolve().is_relative_to(downloads_root):
            raise OrganizeError(f"{source} is not inside the downloads folder")
        if not target.resolve().is_relative_to(link_root):
            raise OrganizeError(f"{target} would be outside the library folder")
        if len(target.name.encode()) > MAX_NAME_BYTES:
            result.skipped.append(f"{target.name[:60]}...: file name too long")
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise OrganizeError(
                f"cannot create the folder {target.parent}: {exc.strerror}"
            ) from exc
        if target.exists() or target.is_symlink():
            if not target.is_symlink() and os.path.samestat(source.stat(), target.stat()):
                result.already_there += 1
                if link.movie:
                    result.movies.append(f"{prefix}{link.movie}")
            else:
                result.conflicts.append(f"{prefix}{target.relative_to(link_library)}")
                logger.warning("organizer: target exists with other content, not overwriting",
                               extra={"target": str(target)})  # fmt: skip
            continue
        try:
            os.link(source, target)
            result.linked += 1
            if link.movie:
                result.movies.append(f"{prefix}{link.movie}")
        except OSError as exc:
            if exc.errno != errno.EXDEV:
                raise OrganizeError(
                    f"cannot link {source.name} into the library: {exc.strerror}"
                ) from exc
            try:
                place_file(source, target)
            except OSError as copy_exc:
                raise OrganizeError(
                    f"cannot copy {source.name} into the library: {copy_exc.strerror}"
                ) from copy_exc
            result.copied += 1
            if link.movie:
                result.movies.append(f"{prefix}{link.movie}")
            logger.warning("organizer: copied instead of hardlinked (different filesystems)",
                           extra={"target": str(target)})  # fmt: skip
    if result.linked + result.copied + result.already_there == 0:
        if result.conflicts:
            raise OrganizeError(
                f"{len(result.conflicts)} target file(s) already exist in the library with other "
                f"content, e.g. {result.conflicts[0]}; nothing was overwritten"
            )
        raise OrganizeError("nothing in the torrent could be put into the library")
    return result


class FileOrganizer:
    """`organize(job, torrent)` for the reconciler: plan, link, ask Jellyfin to refresh.

    Returns the note for a job that is `done` although some files were skipped or conflicted
    (#69); None when everything was filed.
    """

    def __init__(
        self,
        settings: Settings,
        refresher: LibraryRefresher,
        movie_lookup: MovieLookup | None = None,
    ):
        self.settings = settings
        self.refresher = refresher
        # TMDb for a film in a series pack whose name has no year (#161); None = file name only.
        self.movie_lookup = movie_lookup

    def __call__(self, job: Job, torrent: Torrent) -> str | None:
        try:
            meta = parse_metadata(job.metadata)
        except ValidationError as exc:
            raise OrganizeError(
                f"the stored metadata is not valid any more: {exc.error_count()} error(s)"
            ) from exc
        library_name = self.settings.library_dirs[meta.type]
        library = self.settings.data_root / library_name
        downloads = self.settings.downloads_dir
        root = Path(torrent.content_path)
        if not str(root) or not root.is_absolute():
            raise OrganizeError("qBittorrent did not report where the files are")
        if not root.resolve().is_relative_to(downloads.resolve()):
            raise OrganizeError(f"the files are not inside {downloads} ({root})")
        if not root.exists():
            raise OrganizeError(f"the downloaded files are missing: {root}")
        if not library.is_dir():
            raise OrganizeError(
                f"the library folder {library_name} does not exist under {self.settings.data_root} "
                "(run make layout)"
            )

        if isinstance(meta, MovieMetadata):
            plan = (
                plan_movie_package(root, library) if meta.paket else plan_movie(meta, root, library)
            )
        elif isinstance(meta, SeriesMetadata):
            movie_library = self.settings.library_path("movies")
            plan = plan_series(
                meta,
                root,
                library,
                movie_library=movie_library if movie_library.is_dir() else None,
                movie_lookup=self.movie_lookup,
            )
        elif isinstance(meta, AudiobookMetadata):
            plan = plan_audio(meta.author, meta.title, root, library)
        elif isinstance(meta, MusicMetadata):
            plan = plan_audio(meta.artist, meta.album, root, library)
        else:  # pragma: no cover - the union is closed
            raise OrganizeError(f"unknown media type {meta.type!r}")

        result = execute(plan, library, downloads)
        logger.info(
            "organized",
            extra={
                "job_id": job.id,
                "type": meta.type,
                "linked": result.linked,
                "copied": result.copied,
                "already_there": result.already_there,
                "conflicts": len(result.conflicts),
                "skipped": len(result.skipped),
            },
        )
        # Fail soft by design: this only notes the request; Jellyfin trouble never reaches here.
        # A high-priority job asks for the scan right away, skipping the debounce once (#51).
        self.refresher.request_refresh(
            unicodedata.normalize("NFC", library_name), immediate=job.priority > 0
        )
        if result.movies:  # a film from a series pack: the movie library needs its scan too (#161)
            self.refresher.request_refresh(
                unicodedata.normalize("NFC", self.settings.library_dirs["movies"]),
                immediate=job.priority > 0,
            )
        return result_note(result)
