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
"""

from __future__ import annotations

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
