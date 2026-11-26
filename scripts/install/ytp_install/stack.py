"""Bring the running stack to the checked-out version (#110, part 2).

`./install.sh --update` and the autodeploy timer used to carry their own copies of the same
steps. They had drifted: autodeploy recreated the proxy but did not run
`verify_proxy.py --app-only`; the installer did both. This module is the one place that

1. renders the VPN config again for an ExpressVPN file (server addresses rotate),
2. runs `docker compose up -d --build`,
3. recreates the proxy, because Caddy runs with `admin off` and `proxy/` is a bind mount, so
   `up --build` alone never loads a changed Caddyfile (#105),
4. waits until every service is healthy,
5. runs `verify_proxy.py --app-only` and reports the answer.

The two callers still decide what a failure means: `update.py` stops, autodeploy rolls back.
Verify is a post-check: this function reports it, the caller decides.

Before step 2 the state folders of the services that keep data in the install folder are made
(`ensure_state_dirs`): a bind mount with `create_host_path: false` (docker-compose.yml) fails the
whole `up` when its folder is missing, and Docker would make a missing one root-owned, which a
service running as PUID:PGID cannot write. So a plain update, or an autodeploy, of a version
that adds a service with a data folder (ntfy, #153) must create it, with the right owner.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .envfile import parse_env
from .steps import POLL_SECONDS, SERVICES, WAIT_SECONDS, parse_compose_ps, unhealthy_services


class StackError(Exception):
    """Starting the stack failed. The message is safe to show."""

    def __init__(self, message: str, detail: str = ""):
        super().__init__(message)
        self.detail = detail


@dataclass
class StackReport:
    """What `bring_stack_up` did. `verify_ok` is None when the stack was not healthy enough to
    ask (or the proxy could not be recreated, which is the path verify tests)."""

    proxy_ok: bool = True
    healthy: bool = True
    unhealthy: list[str] = field(default_factory=list)
    verify_ok: bool | None = None
    verify_detail: str = ""


def _tail(result: Any) -> str:
    lines = (getattr(result, "stderr", "") or getattr(result, "stdout", "")).strip().splitlines()
    return (lines[-1] if lines else "?")[:200]


# The state folders under the install folder that compose mounts with `create_host_path: false`
# and that a service writes as PUID:PGID. `config/app` is made by the installer's folder step and
# `make layout` (it exists on every installation); a folder added by a later version is made here.
# name: the database files whose owner is fixed too when the folder was made by Docker as root.
STATE_DIRS = {
    "config/ntfy": (
        *("user.db", "user.db-wal", "user.db-shm"),
        *("cache.db", "cache.db-wal", "cache.db-shm"),
    ),
}


def _id(values: dict[str, str], name: str) -> int | None:
    value = values.get(name, "")
    return int(value) if value.isdigit() and int(value) != 0 else None


def ensure_state_dirs(
    root: Path, say: Callable[[str], None], *, dry_run: bool = False
) -> list[str]:
    """Create the missing state folders, owned by PUID:PGID and group-writable (mode 2775).

    Safe to run again: an existing folder is left as it is, except that a root-owned one (made by
    Docker) is handed to PUID:PGID when this runs as root (`./update.sh` does; the autodeploy
    timer runs as the stack's own user, whose folder is already the right owner). Never recursive,
    never through a symbolic link. Returns the folders it created or fixed.
    """
    env_file = root / ".env"
    values = parse_env(env_file.read_text(encoding="utf-8")) if env_file.is_file() else {}
    puid, pgid = _id(values, "PUID"), _id(values, "PGID")
    root_user = os.geteuid() == 0
    changed: list[str] = []
    for name, files in STATE_DIRS.items():
        path = root / name
        if path.is_symlink():
            raise StackError(f"{name} is a symbolic link; make it a real folder", name)
        if not path.exists():
            say(f"+ create {name}" if dry_run else f"creating {name}")
            changed.append(name)
            if dry_run:
                continue
            path.mkdir(parents=True, exist_ok=True)
            os.chmod(path, 0o2775)
            if root_user and puid is not None and pgid is not None:
                os.chown(path, puid, pgid)
        elif not path.is_dir():
            raise StackError(f"{name} exists but is not a folder", name)
        elif root_user and puid is not None and pgid is not None:
            info = path.stat()
            if (info.st_uid, info.st_gid) == (puid, pgid):
                continue
            for file in files:
                if (path / file).is_symlink():
                    raise StackError(f"{name}/{file} is a symbolic link", name)
            say(f"+ hand {name} to {puid}:{pgid}" if dry_run else f"fixing {name} (owner)")
            changed.append(name)
            if dry_run:
                continue
            os.chown(path, puid, pgid)
            os.chmod(path, 0o2775)
            for file in files:
                if (path / file).exists():
                    os.chown(path / file, puid, pgid, follow_symlinks=False)
    return changed


def bring_stack_up(
    root: Path,
    run: Callable[..., Any],
    say: Callable[[str], None],
    *,
    python: str,
    host: str = "",
    wait_seconds: int = WAIT_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    dry_run: bool = False,
) -> StackReport:
    """Do steps 1-5 of the module description. `run(argv, *, stream, timeout, readonly)` returns
    an object with `ok`, `stdout` and `stderr` (the installer's and autodeploy's results both do).

    Raises `StackError` when `docker compose up` fails: without a started stack there is nothing
    to wait for. Everything else (proxy recreate, health, verify) is reported.
    """
    env_file = root / ".env"
    values = parse_env(env_file.read_text(encoding="utf-8")) if env_file.is_file() else {}
    if (
        values.get("VPN_SERVICE_PROVIDER") == "custom"
        and (root / "config" / "expressvpn.ovpn").exists()
    ):
        # Best effort, as before: a missing file already shows up as an unhealthy stack below.
        run(
            [python, str(root / "scripts/vpn/render_ovpn.py")],
            stream=False,
            timeout=300,
            readonly=False,
        )

    ensure_state_dirs(root, say, dry_run=dry_run)

    report = StackReport()
    up = run(
        ["docker", "compose", "up", "-d", "--build"], stream=True, timeout=3600, readonly=False
    )
    if not up.ok:
        raise StackError("docker compose up failed", _tail(up))

    proxy = run(
        ["docker", "compose", "up", "-d", "--force-recreate", "proxy"],
        stream=True,
        timeout=900,
        readonly=False,
    )
    report.proxy_ok = bool(proxy.ok)
    if not report.proxy_ok:
        say(f"the proxy could not be recreated (old Caddyfile?): {_tail(proxy)}")

    if dry_run:
        say("+ wait until " + ", ".join(SERVICES) + " are healthy")
    else:
        waited = 0
        while True:
            result = run(
                ["docker", "compose", "ps", "--all", "--format", "json"],
                stream=False,
                timeout=120,
                readonly=True,
            )
            report.unhealthy = (
                unhealthy_services(parse_compose_ps(result.stdout)) if result.ok else list(SERVICES)
            )
            if not report.unhealthy:
                break
            if waited >= wait_seconds:
                report.healthy = False
                break
            sleep(POLL_SECONDS)
            waited += POLL_SECONDS

    if report.healthy and report.proxy_ok:
        verify = [python, str(root / "scripts/proxy/verify_proxy.py"), "--env-file", ".env"]
        verify.append("--app-only")
        if host and host != "0.0.0.0":
            verify += ["--host", host]
        result = run(verify, stream=True, timeout=300, readonly=False)
        report.verify_ok = bool(result.ok)
        report.verify_detail = _tail(result) if not result.ok else ""
    return report
