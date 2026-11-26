"""Regression guards for issues #5 and #6 (C2): the storage layout and qBittorrent categories.

Same rule as for C0 and C1: a failing test here means a deliberate decision is being
changed, which needs its own issue and a conscious update, not a quick fix to the test.
"""

from __future__ import annotations

import re

import pytest

from tests.helpers.compose import parse_env_file
from tests.helpers.compose_cli import ENV_EXAMPLE, REPO_ROOT

LAYOUT_SCRIPT = REPO_ROOT / "scripts" / "host" / "create-layout.sh"


def test_c2_library_folders_are_the_owners_existing_german_ones():
    """Decision: the media folders already exist directly under /data with these names and
    Jellyfin's libraries point at them. There is NO /data/media/ level, and nothing may
    rename or move them. The names are configurable, and these are the defaults."""
    env = parse_env_file(ENV_EXAMPLE)
    assert env["MEDIA_DIR_MOVIES"] == "Filme"
    assert env["MEDIA_DIR_SERIES"] == "Serien"
    assert env["MEDIA_DIR_AUDIOBOOKS"] == "Hörbücher"
    assert env["MEDIA_DIR_MUSIC"] == "Musik"
    assert env["MEDIA_DIR_PODCASTS"] == "Podcasts"
    assert env["MEDIA_DIR_YOUTUBE"] == "Youtube"


def test_c2_downloads_live_in_their_own_tree_that_jellyfin_never_sees():
    """Decision: unfinished and finished torrents sit in /data/downloads/<type>, outside the
    library folders, so half-finished files never appear in Jellyfin."""
    text = LAYOUT_SCRIPT.read_text(encoding="utf-8")
    assert 'DOWNLOAD_DIRS="movies series audiobooks music incomplete"' in text
    assert "/media" not in text.replace("MEDIA", "")


def script_code() -> str:
    return "\n".join(
        line
        for line in LAYOUT_SCRIPT.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("#")
    )


def split_app_config(code: str) -> tuple[str, str]:
    """(the rest of the script, the body of ensure_state_dir for the app's and ntfy's folders)."""
    match = re.search(r"^ensure_state_dir\(\) \{\n(.*?)^\}\n", code, re.S | re.M)
    assert match, "ensure_state_dir() is gone"
    return code.replace(match.group(0), ""), match.group(1)


@pytest.mark.security
def test_c2_layout_script_never_touches_existing_folders_or_files():
    """Decision: for the MEDIA folders the script only creates what is missing. It must never
    chmod/chown existing folders or recurse into the media (irreplaceable, owned by others).

    The one deliberate exception is the app's own state folder, see the next test."""
    rest, _ = split_app_config(script_code())
    backup = re.search(r"^ensure_backup_dir\(\) \{\n(.*?)^\}\n", rest, re.S | re.M)
    assert backup, "ensure_backup_dir() is gone"
    rest = rest.replace(backup.group(0), "")
    for forbidden in ("chmod", "chown", "rm ", "mv ", "find ", " -R", " -r "):
        assert forbidden not in rest, forbidden
        assert forbidden not in backup.group(1), forbidden
    # The only change it makes to the data tree is creating a folder, owned and moded as configured.
    assert len(re.findall(r"\binstall -d\b", rest)) == 1
    # The backup folder (#41) is created the same way, once, private, and never touched afterwards.
    assert len(re.findall(r"\binstall -d -m 700\b", backup.group(1))) == 1


@pytest.mark.security
def test_c2_only_the_app_state_folder_may_be_handed_over_and_never_recursively():
    """Decision (#9, #153): ./config/app (the app's database folder) and ./config/ntfy (ntfy's
    users) are the only existing folders the script fixes (Docker creates them as root:root, the
    services run as PUID:PGID and cannot write). Only those folders and their database files,
    non-recursively; never anything under DATA_ROOT."""
    _, body = split_app_config(script_code())
    for forbidden in ("rm ", "mv ", "find ", " -R", " -r ", "DATA_ROOT", "data_root", "$root"):
        assert forbidden not in body, forbidden
    targets = re.findall(r"run (?:chown -h|chmod) \S+ (\S+)", body)
    assert targets == ['"$dir"', '"$dir"', '"$dir/$file"']
    # Every chown is -h (never follows a link), and links are refused before any change.
    assert len(re.findall(r"\bchown\b", body)) == len(re.findall(r"\bchown -h\b", body)) == 2
    assert body.count('[ -L "$dir" ]') == 1
    assert body.count('[ -L "$dir/$file" ]') == 1
    assert body.count('for file in "${files[@]}"') == 2
    # The folders it may fix are exactly these two, each with the database files it owns (#9, #153).
    calls = re.findall(r'^\s*ensure_state_dir "\$(\w+)"(.*)$', script_code(), re.M)
    assert calls == [
        ("APP_CONFIG_DIR", " app.db app.db-wal app.db-shm"),
        ("NTFY_CONFIG_DIR", " user.db user.db-wal user.db-shm cache.db cache.db-wal cache.db-shm"),
    ]
