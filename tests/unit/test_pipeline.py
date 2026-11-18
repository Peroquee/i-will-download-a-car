"""Structural checks on .gitlab-ci.yml, so pipeline edits can't silently drop a test level."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CI = yaml.safe_load((REPO_ROOT / ".gitlab-ci.yml").read_text(encoding="utf-8"))
RESERVED = {
    "workflow",
    "stages",
    "variables",
    "default",
    "include",
    "image",
    "services",
    "cache",
    "before_script",
    "after_script",
}
JOBS: dict[str, dict[str, Any]] = {
    name: body
    for name, body in CI.items()
    if name not in RESERVED and not name.startswith(".") and isinstance(body, dict)
}
LEVELS = ("unit", "ui", "integration", "smoke", "system", "regression")
NIGHTLY = "test:nightly-network"  # not a level: the live-network tests of tests/system (#106)
NOT_NIGHTLY = {"when": "never", "if": '$YTP_NIGHTLY == "1"'}


def resolved(job: dict[str, Any]) -> dict[str, Any]:
    """Apply `extends` (in order, later wins) like GitLab does, one level of merging."""
    merged: dict[str, Any] = {}
    parents = job.get("extends", [])
    for parent in [parents] if isinstance(parents, str) else parents:
        merged.update(resolved(CI[parent]))
    merged.update({k: v for k, v in job.items() if k != "extends"})
    return merged


def script_text(job: dict[str, Any]) -> str:
    def flat(items: Any) -> list[str]:
        if isinstance(items, str):
            return [items]
        return [s for item in items or [] for s in flat(item)]

    return "\n".join(flat(job.get("script")))


def test_stages_are_the_test_levels_in_order():
    assert CI["stages"] == ["lint", *LEVELS]


@pytest.mark.parametrize("level", LEVELS)
def test_every_test_level_has_exactly_one_job_running_its_folder(level):
    runners = [
        n
        for n, j in JOBS.items()
        if f"pytest tests/{level}" in script_text(resolved(j)) and n != NIGHTLY
    ]
    assert runners == [f"test:{level}"]
    assert resolved(JOBS[f"test:{level}"])["stage"] == level


@pytest.mark.parametrize("name", sorted(JOBS))
def test_job_stage_exists(name):
    assert resolved(JOBS[name])["stage"] in CI["stages"]


@pytest.mark.parametrize("level", ["ui", "integration"])
def test_the_ui_and_integration_jobs_do_not_wait_for_the_unit_job(level):
    """#143: a merge request takes the slowest job, not the sum: these start with the unit job."""
    assert resolved(JOBS[f"test:{level}"]).get("needs") == []


def test_the_unit_job_runs_on_two_processes_by_file():
    script = script_text(resolved(JOBS["test:unit"]))
    assert "-n 2" in script
    assert "--dist loadfile" in script, "a file stays on one process (its tests share module state)"


@pytest.mark.parametrize("name", sorted(JOBS))
def test_needs_reference_real_jobs(name):
    for need in resolved(JOBS[name]).get("needs", []):
        target = need if isinstance(need, str) else need["job"]
        assert target in JOBS, f"{name} needs unknown job {target}"


DAEMON_JOBS = {"test:smoke", "test:system", "test:regression"}


def test_only_daemon_jobs_use_the_dedicated_host_runner():
    tagged = {n for n, j in JOBS.items() if "ytp-host" in resolved(j).get("tags", [])}
    assert tagged == DAEMON_JOBS


@pytest.mark.security
def test_no_job_runs_on_the_shared_linux_runner():
    """Decision: the shared runner has no host daemon and must not get one (root on its host)."""
    for name, job in JOBS.items():
        assert "linux" not in resolved(job).get("tags", []), name


def test_daemon_jobs_are_gated_on_the_host_runner_variable():
    """Until the ytp-host runner exists they must be absent, not failing, not allowed to fail."""
    for name in sorted(DAEMON_JOBS):
        job = resolved(JOBS[name])
        # a nightly run (YTP_NIGHTLY=1) never starts them; otherwise the host-runner gate decides
        assert job["rules"] == [NOT_NIGHTLY, {"if": '$YTP_HOST_RUNNER == "1"'}], name
        assert "allow_failure" not in job, name


def test_gated_jobs_never_need_a_job_outside_the_gate():
    """A needs on a job that is absent from the pipeline makes GitLab reject the whole pipeline."""
    gated = DAEMON_JOBS
    for name, job in JOBS.items():
        for need in resolved(job).get("needs", []):
            target = need if isinstance(need, str) else need["job"]
            if target in gated:
                assert name in gated, f"{name} needs gated job {target}"


def test_daemon_jobs_fail_instead_of_skipping_missing_capabilities():
    for name in sorted(DAEMON_JOBS):
        assert resolved(JOBS[name])["variables"]["REQUIRE_CAPABILITIES"] == "1"


@pytest.mark.parametrize("name", [n for n in JOBS if n.startswith("test:")])
def test_test_jobs_publish_junit_reports(name):
    job = resolved(JOBS[name])
    assert "$PYTEST_COMMON" in script_text(job)
    assert job["artifacts"]["reports"]["junit"] == "reports/junit-*.xml"
    assert job["artifacts"]["when"] == "always"


def test_junit_path_is_per_job():
    assert "--junitxml=reports/junit-$CI_JOB_NAME_SLUG.xml" in CI["variables"]["PYTEST_COMMON"]


@pytest.mark.security
def test_secret_scan_covers_full_history():
    job = JOBS["lint:secrets"]
    assert job["variables"]["GIT_DEPTH"] == 0
    assert "gitleaks git" in script_text(job)


@pytest.mark.security
def test_secret_scan_reads_only_the_history_of_the_pipelines_commit():
    """Without --log-opts gitleaks scans `git log --all`: the other branches the runner's clone
    holds, so one branch's finding failed everybody's pipeline."""
    text = script_text(JOBS["lint:secrets"])
    assert '--log-opts="--full-history HEAD"' in text
    assert "--all" not in text


def test_lint_covers_python_yaml_and_shell():
    text = "\n".join(script_text(resolved(j)) for n, j in JOBS.items() if n.startswith("lint:"))
    for tool in ("ruff check", "ruff format --check", "yamllint", "shellcheck"):
        assert tool in text


def test_the_unit_job_installs_the_apps_test_requirements():
    text = script_text({"script": resolved(JOBS["test:unit"]).get("before_script")})
    assert "pip install -q -r requirements-app.txt" in text


def test_the_unit_job_installs_git_for_the_autodeploy_tests():
    """tests/unit/test_autodeploy.py builds real repositories; without git they would be skipped
    (and fail in CI on purpose), so the job must install it before pytest runs."""
    text = script_text({"script": resolved(JOBS["test:unit"]).get("before_script")})
    assert "apt-get install" in text
    assert "git=1:2.39.*" in text
    assert "nodejs=18.*" in text, "the UI tests need node"


def test_the_integration_job_does_not_need_the_apps_dependencies():
    # It runs on an Alpine image with a newer Python, where pydantic-core has no wheel.
    text = script_text({"script": resolved(JOBS["test:integration"]).get("before_script")})
    assert "requirements-app.txt" not in text


# --- the UI job: a pinned browser, no Docker rights (#106) -------------------------------------


def test_the_ui_job_runs_its_browser_as_a_service_pinned_by_digest():
    """The browser is a Selenium container the runner starts next to the job: no docker.sock, no
    dind. The image is named by tag AND digest so a pipeline never runs an unannounced Chrome."""
    job = resolved(JOBS["test:ui"])
    image = CI["variables"]["SELENIUM_IMAGE"]
    assert image.startswith("selenium/standalone-chrome:")
    tag, digest = image.split(":", 1)[1].split("@")
    assert tag not in ("latest", "")
    assert len(digest) == len("sha256:") + 64
    assert digest.startswith("sha256:")
    services = job["services"]
    assert [service["name"] for service in services] == ["$SELENIUM_IMAGE"]
    assert services[0]["alias"] == "selenium"
    assert job["variables"]["YTP_UI_SELENIUM_URL"] == "http://selenium:4444"


def test_the_ui_job_lets_the_browser_reach_the_app_in_the_job_container():
    job = resolved(JOBS["test:ui"])
    assert job["variables"]["YTP_UI_BIND"] == "0.0.0.0"
    assert "YTP_UI_HOST" in script_text(job)
    assert "hostname -i" in script_text(job)


def test_the_ui_job_installs_no_browser_and_asks_for_no_docker_rights():
    job = resolved(JOBS["test:ui"])
    text = str(job)
    assert "apt-get" not in text
    assert "chromium" not in text
    assert "docker.sock" not in text
    assert "privileged" not in text
    assert "dind" not in text
    assert "tags" not in job, "the UI job runs on the shared runner like the others"


# --- the nightly network run (#106) -------------------------------------------------------------


def test_the_nightly_job_runs_only_from_a_schedule_or_by_hand_with_the_variable():
    """Never in a merge request's pipeline, so it can never block one."""
    rules = resolved(JOBS[NIGHTLY])["rules"]
    assert len(rules) == 1
    condition = rules[0]["if"]
    assert '$YTP_NIGHTLY == "1"' in condition
    assert "schedule" in condition
    assert "merge_request_event" not in condition
    assert "when" not in rules[0] or rules[0]["when"] == "on_success"


def test_the_nightly_job_needs_nothing_from_the_host_and_runs_only_the_marked_tests():
    job = resolved(JOBS[NIGHTLY])
    assert "tags" not in job, "it runs on the shared runner: no Docker, no VPN, no torrent"
    assert job["needs"] == []
    assert job["variables"]["YTP_NETWORK_TESTS"] == "1"
    assert "-m nightly" in script_text(job)
    text = str(job)
    for word in ("docker.sock", "privileged", "dind", "ytp-host", "qbittorrent", "gluetun"):
        assert word not in text, word


def test_the_nightly_job_sends_its_message_after_the_run_and_never_fails_on_it():
    job = resolved(JOBS[NIGHTLY])
    after = "\n".join(job["after_script"])
    assert "scripts/ops/nightly_alert.py" in after
    assert "allow_failure" not in job


def test_every_other_job_stays_out_of_a_nightly_run():
    """A scheduled pipeline with YTP_NIGHTLY=1 runs the nightly job and nothing else, so the
    alarm of the nightly run is never about an unrelated failure."""
    for name, job in JOBS.items():
        if name == NIGHTLY:
            continue
        rules = resolved(job).get("rules") or []
        assert rules, name
        assert rules[0] == NOT_NIGHTLY, name


def test_the_nightly_selection_holds_only_network_tests_that_need_no_host():
    """What the marker may be put on: tests of the live internet. Not Docker, not the tunnel, not
    a torrent client, not the VPN, and not a real-size download."""
    tests = REPO_ROOT / "tests" / "system"
    marked = [
        path
        for path in sorted(tests.glob("test_*.py"))
        if "pytest.mark.nightly" in path.read_text(encoding="utf-8")
    ]
    assert marked, "no test carries the nightly marker"
    for path in marked:
        text = path.read_text(encoding="utf-8")
        assert "pytest.mark.network" in text, path.name
        for word in (
            "mark.docker",
            "mark.tun",
            "qbit",
            "gluetun",
            "piratebay",
            "magnet",
            "mark.slow",
        ):
            assert word not in text.lower(), f"{path.name} mentions {word}"
