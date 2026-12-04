"""Shared fixtures and the test-level rules for the whole suite.

Every test lives in tests/<level>/ and gets that level as a marker automatically,
so `pytest -m unit` and friends select by folder without anyone remembering to
decorate tests. Capability markers (docker, tun, network) skip cleanly with a
reason when the capability is missing, unless REQUIRE_CAPABILITIES=1 is set
(CI does that on the ytp-host runner), in which case a missing capability fails
the run instead of silently skipping it.
"""

from __future__ import annotations

import contextlib
import contextvars
import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.helpers import ci_split
from tests.helpers import docker as docker_helpers
from tests.helpers.compose_cli import compose_cli_available

REPO_ROOT = Path(__file__).resolve().parent.parent
LEVELS = ("unit", "ui", "integration", "smoke", "system", "regression")

# --- the test admin (#44, #76) ---------------------------------------------------------------
# Most tests are about something else, so by default every request counts as a test admin. The
# hook is `create_app(test_account=...)` and app.state; production has no global switch. Tests
# import `create_app` from ytp.main at module import time, so it is wrapped here ONCE, before
# the test modules are imported, and the wrapper reads the account of the running test.
try:
    from ytp import main as _ytp_main
    from ytp.accounts import Account as _Account
except ModuleNotFoundError:  # the integration job has no app dependencies: no app to build
    _ytp_main = None

_TEST_ADMIN = (
    None
    if _ytp_main is None
    else _Account(1, "test-admin", "admin", False, "2026-01-01T00:00:00.000Z", None)
)
_TEST_ACCOUNT: contextvars.ContextVar = contextvars.ContextVar("test_account", default=None)
_UNSET = object()

if _ytp_main is not None:
    _real_create_app = _ytp_main.create_app

    def _create_app_with_test_account(settings=None, *, test_account=_UNSET, **kwargs):
        if test_account is _UNSET:
            test_account = _TEST_ACCOUNT.get()
        return _real_create_app(settings, test_account=test_account, **kwargs)

    _ytp_main.create_app = _create_app_with_test_account


FULL_COLLECTION = pytest.StashKey[tuple]()  # every collected item, before a CI node took its share


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    for item in items:
        parts = Path(str(item.fspath)).relative_to(REPO_ROOT / "tests").parts
        level = parts[0] if parts else ""
        if level not in LEVELS:
            raise pytest.UsageError(
                f"{item.nodeid}: tests must live in one of tests/{{{','.join(LEVELS)}}}/"
            )
        item.add_marker(getattr(pytest.mark, level))
    # The unit job runs on the nodes of a GitLab `parallel:` job, each with a share of the FILES
    # (tests/helpers/ci_split.py); without CI_NODE_TOTAL nothing is split and everything runs.
    config.stash[FULL_COLLECTION] = tuple(items)
    try:
        index, total = ci_split.node_from_env(os.environ)
    except ValueError as error:
        raise pytest.UsageError(str(error)) from error
    if total > 1:
        selected, deselected = ci_split.select(items, index, total)
        config.hook.pytest_deselected(items=deselected)
        items[:] = selected
        files = len({ci_split.file_of(item) for item in selected})
        reporter = config.pluginmanager.get_plugin("terminalreporter")
        if reporter is not None:
            reporter.write_line(
                f"unit split: node {index + 1} of {total}: {files} test files, "
                f"{len(selected)} of {len(selected) + len(deselected)} tests"
            )


def _require_or_skip(available: bool, reason: str) -> None:
    if available:
        return
    if os.environ.get("REQUIRE_CAPABILITIES") == "1":
        pytest.fail(f"required capability missing: {reason}")
    pytest.skip(reason)


def pytest_runtest_setup(item: pytest.Item) -> None:
    if item.get_closest_marker("compose"):
        _require_or_skip(compose_cli_available(), "docker compose CLI not installed")
    if item.get_closest_marker("docker"):
        _require_or_skip(docker_helpers.daemon_available(), "Docker daemon not reachable")
    if item.get_closest_marker("tun"):
        _require_or_skip(docker_helpers.daemon_available(), "Docker daemon not reachable")
        # The device must exist on the Docker *host*, which is not necessarily
        # where pytest runs (docker executor talks to the host daemon via socket).
        _require_or_skip(docker_helpers.daemon_has_tun(), "Docker host has no /dev/net/tun")


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture(autouse=True)
def _no_real_channel_listing(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest):
    """The channel poller asks yt-dlp (YouTube) for a channel's videos. A test must never do that
    by accident (an app made with `create_app` has a real lister): it fails like a network error
    unless the test passes its own `extract`. Tests of the real thing are gated system tests."""
    if request.node.get_closest_marker("real_ytdlp"):
        return

    def refuse(url, options, limit):
        raise OSError("tests do not list channels on YouTube")

    # The integration job runs without the app's packages. Importing the module then fails
    # inside config -> search -> an adapter -> pydantic; pytest's monkeypatch wraps that
    # ModuleNotFoundError in an ImportError, so suppress both (ImportError covers the first).
    with contextlib.suppress(ImportError):  # a job without the app's packages: no app
        monkeypatch.setattr("ytp.channel_videos._list_with_ytdlp", refuse)
        monkeypatch.setattr("ytp.channel_videos._list_playlist_with_ytdlp", refuse)  # #156


@pytest.fixture(autouse=True)
def _no_background_ticks_at_start(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest):
    """The app's scheduler runs the reconciler, the priority manager and the pollers once right
    when the app starts (`run_immediately`), in a scheduler thread, while the test is still
    arranging its jobs and its fake qBittorrent. That race made tests flaky under load (#151: a
    cancelled torrent was deleted twice, a queued job failed under the test's feet). An app built
    in a test therefore starts quiet: only the heartbeat runs at once, every other job first runs
    after its own interval (30 s and more, longer than a test); a test that wants a tick calls
    the job itself (`app.state.reconciler.run_once()`). `@pytest.mark.live_scheduler` keeps the
    production behaviour. The scheduler's own tests build `AppScheduler` directly and are not
    affected."""
    if _ytp_main is None or request.node.get_closest_marker("live_scheduler"):
        return
    from ytp.scheduler import HEARTBEAT_JOB_ID, AppScheduler

    class QuietScheduler(AppScheduler):
        def add_interval_job(self, func, *, job_id, seconds, args=(), run_immediately=False):
            super().add_interval_job(
                func,
                job_id=job_id,
                seconds=seconds,
                args=args,
                run_immediately=run_immediately and job_id == HEARTBEAT_JOB_ID,
            )

    monkeypatch.setattr(_ytp_main, "AppScheduler", QuietScheduler)


@pytest.fixture(autouse=True)
def _test_admin(request: pytest.FixtureRequest) -> Iterator[None]:
    """Issue #44: the app needs a login for nearly everything. Tests of other things should not
    each have to log in, so by default every request counts as a test admin, injected into the
    apps the test builds through `create_app(test_account=...)` (#76). A test of the real login
    is marked `real_auth` and gets no such account."""
    if _ytp_main is None:
        yield
        return
    account = None if request.node.get_closest_marker("real_auth") else _TEST_ADMIN
    token = _TEST_ACCOUNT.set(account)
    try:
        yield
    finally:
        _TEST_ACCOUNT.reset(token)
