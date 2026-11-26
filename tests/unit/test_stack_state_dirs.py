"""The state folders a plain update must create (issue #153): `ytp_install.stack`.

docker-compose.yml mounts `./config/ntfy` with `create_host_path: false`, so a missing folder
stops `docker compose up`, and a folder Docker makes itself is root-owned and unwritable for
ntfy (it runs as PUID:PGID). `./update.sh` and the autodeploy timer both go through
`bring_stack_up`, which therefore makes the folder first.
"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "install"))

from ytp_install import stack

pytestmark = pytest.mark.unit

FOLDER = "config/ntfy"


@pytest.fixture
def root(tmp_path) -> Path:
    install = tmp_path / "install"
    (install / "config" / "app").mkdir(parents=True)
    (install / ".env").write_text(f"PUID={os.getuid()}\nPGID={os.getgid()}\n", encoding="utf-8")
    return install


def say_into(lines: list[str]):
    return lines.append


def test_a_missing_folder_is_created_group_writable(root):
    lines: list[str] = []
    changed = stack.ensure_state_dirs(root, say_into(lines))
    assert changed == [FOLDER]
    folder = root / FOLDER
    assert folder.is_dir()
    assert stat.S_IMODE(folder.stat().st_mode) == 0o2775
    assert lines == ["creating config/ntfy"]


def test_running_it_again_changes_nothing_and_keeps_the_contents(root):
    stack.ensure_state_dirs(root, say_into([]))
    (root / FOLDER / "user.db").write_text("users")
    before = (root / FOLDER).stat().st_mtime_ns
    lines: list[str] = []
    assert stack.ensure_state_dirs(root, say_into(lines)) == []
    assert lines == []
    assert (root / FOLDER).stat().st_mtime_ns == before
    assert (root / FOLDER / "user.db").read_text() == "users"


def test_a_dry_run_only_says_what_it_would_do(root):
    lines: list[str] = []
    assert stack.ensure_state_dirs(root, say_into(lines), dry_run=True) == [FOLDER]
    assert not (root / FOLDER).exists()
    assert lines == ["+ create config/ntfy"]


@pytest.mark.security
def test_a_symbolic_link_is_refused(root, tmp_path):
    victim = tmp_path / "victim"
    victim.mkdir()
    (root / FOLDER).symlink_to(victim)
    with pytest.raises(stack.StackError, match="symbolic link"):
        stack.ensure_state_dirs(root, say_into([]))
    assert list(victim.iterdir()) == []


def test_a_file_in_its_place_is_refused(root):
    (root / FOLDER).write_text("x")
    with pytest.raises(stack.StackError, match="not a folder"):
        stack.ensure_state_dirs(root, say_into([]))


class Chown:
    """Stands in for os.chown, so the root-only branch can be tested without being root."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int, int]] = []

    def __call__(self, path, uid, gid, *, follow_symlinks=True):
        self.calls.append((Path(path).name, uid, gid))


def as_root(monkeypatch) -> Chown:
    chown = Chown()
    monkeypatch.setattr(stack.os, "geteuid", lambda: 0)
    monkeypatch.setattr(stack.os, "chown", chown)
    return chown


def test_as_root_a_new_folder_is_handed_to_the_stack_user(root, monkeypatch):
    (root / ".env").write_text("PUID=1001\nPGID=1002\n", encoding="utf-8")
    chown = as_root(monkeypatch)
    stack.ensure_state_dirs(root, say_into([]))
    assert chown.calls == [("ntfy", 1001, 1002)]


def test_as_root_a_folder_docker_made_is_handed_over_with_its_databases(root, monkeypatch):
    (root / ".env").write_text("PUID=1001\nPGID=1002\n", encoding="utf-8")
    folder = root / FOLDER
    folder.mkdir()
    (folder / "user.db").write_text("users")
    (folder / "cache.db-wal").write_text("wal")
    (folder / "other.txt").write_text("not ours to touch")
    chown = as_root(monkeypatch)
    lines: list[str] = []
    assert stack.ensure_state_dirs(root, say_into(lines)) == [FOLDER]
    assert sorted(chown.calls) == [
        ("cache.db-wal", 1001, 1002),
        ("ntfy", 1001, 1002),
        ("user.db", 1001, 1002),
    ]
    assert lines == ["fixing config/ntfy (owner)"]


def test_as_root_a_folder_with_the_right_owner_is_left_alone(root, monkeypatch):
    (root / FOLDER).mkdir()
    (root / ".env").write_text(f"PUID={os.getuid()}\nPGID={os.getgid()}\n", encoding="utf-8")
    chown = as_root(monkeypatch)
    assert stack.ensure_state_dirs(root, say_into([])) == []
    assert chown.calls == []


@pytest.mark.security
def test_as_root_a_database_symlink_is_refused_before_anything_changes(root, monkeypatch, tmp_path):
    (root / ".env").write_text("PUID=1001\nPGID=1002\n", encoding="utf-8")
    folder = root / FOLDER
    folder.mkdir()
    (folder / "user.db").symlink_to(tmp_path / "elsewhere")
    chown = as_root(monkeypatch)
    with pytest.raises(stack.StackError, match="symbolic link"):
        stack.ensure_state_dirs(root, say_into([]))
    assert chown.calls == []


def test_without_ids_in_env_only_the_folder_is_made(root, monkeypatch):
    (root / ".env").write_text("TZ=Europe/Berlin\n", encoding="utf-8")
    chown = as_root(monkeypatch)
    stack.ensure_state_dirs(root, say_into([]))
    assert (root / FOLDER).is_dir()
    assert chown.calls == []


def test_the_folder_exists_before_compose_up_runs(root):
    seen: dict[str, bool] = {}

    def run(argv, **kwargs):
        if argv[:3] == ["docker", "compose", "up"] and "up" not in seen:
            seen["up"] = (root / FOLDER).is_dir()
        out = '{"Service": "%s", "State": "running", "Health": "healthy"}'
        return SimpleNamespace(
            ok=True,
            stdout="\n".join(out % s for s in stack.SERVICES),
            stderr="",
        )

    stack.bring_stack_up(root, run, say_into([]), python="python3", wait_seconds=0)
    assert seen == {"up": True}


def test_a_dry_run_of_the_stack_creates_nothing(root):
    lines: list[str] = []

    def run(argv, **kwargs):
        return SimpleNamespace(ok=True, stdout="", stderr="")

    stack.bring_stack_up(root, run, say_into(lines), python="python3", dry_run=True)
    assert not (root / FOLDER).exists()
    assert "+ create config/ntfy" in lines


def test_the_folder_list_matches_the_composes_bind_mounts_with_no_host_path_creation():
    """A new `create_host_path: false` folder in the compose file must be listed here."""
    from tests.helpers.compose import load_compose, services

    root = Path(__file__).resolve().parents[2]
    compose = services(load_compose(root / "docker-compose.yml"))
    needed = set()
    for service in compose.values():
        for volume in service.get("volumes", []):
            if isinstance(volume, dict) and volume.get("bind", {}).get("create_host_path") is False:
                needed.add(str(volume["source"]).removeprefix("./"))
    # config/app exists on every installation (the installer's folder step makes it first).
    assert needed - {"config/app"} == set(stack.STATE_DIRS)
