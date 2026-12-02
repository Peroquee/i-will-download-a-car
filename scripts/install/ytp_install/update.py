"""Updating an existing installation: `./install.sh --update` and `./update.sh`.

In this order, and it stops at the first failure with the old version still running:

0. (only after step 2 changed the code) the installer **starts itself again** with the new code
   (`install.sh --update --after-pull`): Python has the old modules in memory, so without this a
   step that the new version added (or changed) would only run at the *next* update. The second
   run skips steps 1 and 2 (`--after-pull`), so nothing is backed up or pulled twice and it cannot
   loop;
1. a **backup** of the database, config and .env (`scripts/ops/backup.py create`): without a
   backup nothing is changed;
2. `git pull --ff-only` (as the person who owns the folder, not as root);
3. new settings of the template are added to `.env` with their defaults (otherwise a new required
   setting would stop `docker compose`); nothing the owner set is touched;
4. the VPN file is rendered again (server addresses rotate);
4b. an installation from before the accounts (#44) gets its first admin: the password is asked once
   (the web login's name is kept) and written as a scrypt hash (`scripts/app/set_admin.py`);
5. `bring_stack_up` (shared with autodeploy, #110): `docker compose up -d --build`, then
   `docker compose up -d --force-recreate proxy` so a changed `proxy/Caddyfile` is loaded
   (Caddy runs with `admin off` and the file is bind-mounted, so `up --build` alone leaves the
   old container running), the wait until every service is healthy, and `verify_proxy.py
   --app-only` (the app port passes the app through and sends no Basic authentication challenge;
   it needs no qBittorrent login);
6. qBittorrent's categories and the Web UI settings of the proxy are applied again through its
   API (a qBittorrent.conf from before the proxy lacks them; this needs no stop of qBittorrent);
7. the host checks.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable

from . import answers as ans
from .envfile import apply_settings, missing_settings, parse_env, write_env
from .stack import StackError, bring_stack_up
from .steps import (
    LATER_SETTINGS,
    PLACEHOLDER,
    Context,
    StepError,
    admin_hash_set,
    set_admin,
    step_qbit,
)


def sync_env_defaults(ctx: Context) -> list[str]:
    """Add the template's new settings to .env; returns their names."""
    example = (ctx.root / ".env.example").read_text(encoding="utf-8")
    current = ctx.env_path.read_text(encoding="utf-8")
    added = missing_settings(example, current)
    if not added:
        return []
    text = apply_settings(current, added)
    ctx.say(ctx.tr("env.added", names=", ".join(sorted(added))))
    # settings the installer fills in itself right after (the admin password is asked next)
    placeholders = sorted(
        k for k, v in added.items() if v == PLACEHOLDER and k not in LATER_SETTINGS
    )
    if placeholders:
        ctx.say(ctx.tr("env.placeholder", names=", ".join(placeholders)))
    if ctx.dry_run:
        ctx.say("+ add the new settings to .env (the old file is backed up first)")
        return sorted(added)
    backup = write_env(ctx.env_path, text, ctx.now())
    if backup is not None:
        ctx.say(ctx.tr("backup.made", name=backup.name))
        ctx.hand_back(backup)
    ctx.hand_back(ctx.env_path)
    return sorted(added)


def ensure_admin(ctx: Context, conv) -> None:
    """An installation from before the accounts (#44) has no admin. Its web login becomes the
    first admin: the same name (PROXY_USER), a password asked once (the old one is only a bcrypt
    hash and cannot be reused)."""
    env = parse_env(ctx.env_path.read_text(encoding="utf-8"))
    if admin_hash_set(env):
        return
    user = env.get("PROXY_USER", "")
    if ans.check_user(user) is not None:
        user = "admin"
    ctx.say("")
    ctx.say(ctx.tr("update.admin", user=user))
    password = ctx.answers.web_password
    if not password and not ctx.dry_run:
        password = conv.secret(
            "update.admin_password.ask", ans.check_web_password, twice=True, n=ans.MIN_WEB_PASSWORD
        )
    if ctx.dry_run:
        ctx.say("+ make the first admin account of the app (asks for a password)")
        return
    ctx.runner.register_secrets([password])
    set_admin(ctx, user, password)
    ctx.hand_back(ctx.env_path)


def as_owner(ctx: Context, argv: list[str]) -> list[str]:
    """Run git as the person who owns the folder, not as root (root would meet git's "dubious
    ownership" check, and the pulled files must stay theirs)."""
    if os.geteuid() == 0 and ctx.login.name != "root":
        return ["runuser", "-u", ctx.login.name, "--", *argv]
    return argv


def head_of(ctx: Context) -> str | None:
    """The commit the folder is at, or None when it cannot be told."""
    result = ctx.runner.run(as_owner(ctx, ["git", "rev-parse", "HEAD"]), readonly=True)
    return result.stdout.strip() or None if result.ok else None


def run_update(
    ctx: Context,
    state,
    conv,
    *,
    after_pull: bool = False,
    restart: Callable[[], None] | None = None,
) -> int:
    """`restart` replaces this process by a second run of the installer (it does not return when it
    works). `after_pull` marks that second run: the backup and the pull are already done."""
    say = ctx.say
    say("")
    say(ctx.tr("update.start"))
    runner = ctx.runner

    if after_pull:
        say(ctx.tr("update.after_pull"))
    else:
        say(ctx.tr("update.backup"))
        if not runner.run([ctx.script("ops", "backup.py"), "create"], stream=True).ok:
            say(ctx.tr("update.backup_failed"))
            return 1

        if (ctx.root / ".git").exists():
            say(ctx.tr("update.pull"))
            before = head_of(ctx)
            if not runner.run(as_owner(ctx, ["git", "pull", "--ff-only"]), stream=True).ok:
                say(ctx.tr("update.pull_failed"))
                return 1
            after = head_of(ctx)
            if restart is not None and before and after and before != after:
                # The code on disk is new, the code in memory is old: go on with the new one.
                say(ctx.tr("update.restart"))
                try:
                    restart()
                except OSError as error:  # could not start it: finish with the old code, as before
                    say(ctx.tr("update.restart_failed", error=str(error)))

    try:
        sync_env_defaults(ctx)
        ensure_admin(ctx, conv)
        try:
            report = bring_stack_up(
                ctx.root,
                lambda argv, **kwargs: runner.run(argv, **kwargs),
                say,
                python=sys.executable,
                host=ctx.answers.lan_address,
                wait_seconds=ctx.wait_seconds,
                sleep=ctx.sleep,
                dry_run=ctx.dry_run,
            )
        except StackError as error:
            raise StepError("step.start.hint", error.detail) from error
        if not report.proxy_ok:
            raise StepError("step.start.hint")
        if not report.healthy:
            raise StepError("step.start.hint", ", ".join(report.unhealthy))
        if report.verify_ok is False:
            raise StepError("step.checks.hint", report.verify_detail)
        if ctx.answers.qbit_password:
            # categories and the Web UI settings of the proxy, through its API (idempotent)
            step_qbit(ctx)
        if not runner.run(
            [ctx.script("host", "check-host.sh"), "--env-file", ".env"], stream=True
        ).ok:
            raise StepError("step.checks.hint")
    except StepError as error:
        say("")
        say(ctx.tr(error.hint))
        if error.detail and error.detail != error.hint:
            say("  " + error.detail.splitlines()[-1][:300])
        return 1
    say(ctx.tr("update.done"))
    return 0
