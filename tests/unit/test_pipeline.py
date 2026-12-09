"""Structural checks on .gitlab-ci.yml, so pipeline edits can't silently drop a test level."""

from __future__ import annotations

import re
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
# The scheduled pipelines (#106, #155): each has one variable and runs only its own job(s).
NOT_NIGHTLY = {
    "when": "never",
    "if": '$YTP_NIGHTLY == "1" || $YTP_AUDIT == "1" || $YTP_RENOVATE == "1"',
}
AUDIT = "audit:pip"
RENOVATE = "renovate"
RENOVATE_ALERT = "renovate:alert"
RENOVATE_VALIDATE = "renovate:validate"
SCHEDULED_ONLY = {NIGHTLY, AUDIT, RENOVATE, RENOVATE_ALERT}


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


def test_stages_are_the_test_levels_in_order_and_the_maintenance_runs_come_last():
    assert CI["stages"] == ["lint", *LEVELS, "maintenance"]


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


def test_the_unit_job_runs_on_two_nodes_each_in_one_process():
    """The job container's memory limit (1.2 GB) is below what one process over every unit test
    needs (about 1.5 GB), and two xdist workers in one container need twice that: so the job is
    split over two GitLab nodes, each with half of the test FILES (tests/helpers/ci_split.py) in
    ONE process."""
    job = resolved(JOBS["test:unit"])
    assert job["parallel"] == 2
    script = script_text(job)
    assert "-n " not in script.replace("-ra", ""), "no xdist: one process per node"
    assert "--dist" not in script
    assert "pytest tests/unit $PYTEST_COMMON" in script


def test_a_hung_unit_job_cannot_hold_the_serial_runner():
    """A hung node ends by its timeout, a timeout is not retried (the default retry would hold the
    runner twice as long); the guard applies to every node of the split."""
    job = resolved(JOBS["test:unit"])
    assert job["timeout"] == "30m"
    assert "stuck_or_timeout_failure" not in job["retry"]["when"]
    assert job["retry"]["max"] == 1


def test_every_node_logs_its_memory_before_and_after_the_tests_and_keeps_the_result():
    job = resolved(JOBS["test:unit"])
    lines = script_text(job).splitlines()
    before = "cat /sys/fs/cgroup/memory.max /sys/fs/cgroup/memory.peak 2>/dev/null; free -m || true"
    run = next(i for i, line in enumerate(lines) if line.startswith("pytest"))
    assert lines.index(before) < run
    assert lines[run].endswith("|| status=$?"), "the peak is read even when pytest fails"
    peak = [i for i, line in enumerate(lines) if "memory.peak" in line and i > run]
    assert peak, "the peak of the node is printed after the tests"
    assert "CI_NODE_INDEX" in lines[peak[0] - 1], "...and says whose it is"
    tail = "\n".join(lines[run:])
    assert "memory.stat" in tail
    assert "memory.events" in tail
    assert lines[-1].endswith("exit ${status:-0}")
    assert "after_script" not in job, "an after_script runs in a fresh control group: no peak there"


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
        if name in SCHEDULED_ONLY:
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


# --- the dependency audit and Renovate (#155) ---------------------------------------------------

SCHEDULE_CONTEXTS = {
    "nightly": {"YTP_NIGHTLY": "1"},
    "audit": {"YTP_AUDIT": "1"},
    "renovate": {"YTP_RENOVATE": "1"},
}


def condition_holds(expression: str, variables: dict[str, str]) -> bool:
    """The few `if:` forms of this file: `$VAR == "x"`, `&&`, `||` and brackets."""
    python = re.sub(r"\$([A-Z_]+)", lambda m: f"variables.get('{m.group(1)}', '')", expression)
    python = python.replace("&&", " and ").replace("||", " or ")
    return bool(eval(python, {"__builtins__": {}}, {"variables": variables}))


def jobs_in(variables: dict[str, str], source: str, *, changed: bool = True) -> set[str]:
    """The jobs a pipeline of this source and these variables contains (when: never = absent).
    `changed` stands for the `changes:` rules: the files they name did (not) change."""
    context = {"CI_PIPELINE_SOURCE": source, **variables}
    found = set()
    for name, job in JOBS.items():
        for rule in resolved(job).get("rules") or []:
            if "if" in rule and not condition_holds(rule["if"], context):
                continue
            if "changes" in rule and not changed:
                continue
            if rule.get("when") != "never":
                found.add(name)
            break
    return found


def test_each_scheduled_pipeline_holds_its_own_jobs_and_nothing_else():
    assert jobs_in(SCHEDULE_CONTEXTS["nightly"], "schedule") == {NIGHTLY}
    assert jobs_in(SCHEDULE_CONTEXTS["audit"], "schedule") == {AUDIT}
    assert jobs_in(SCHEDULE_CONTEXTS["renovate"], "schedule") == {RENOVATE, RENOVATE_ALERT}


@pytest.mark.parametrize("source", ["schedule", "web", "api"])
def test_the_scheduled_jobs_also_start_by_hand_or_through_the_api(source):
    assert AUDIT in jobs_in(SCHEDULE_CONTEXTS["audit"], source)
    assert RENOVATE in jobs_in(SCHEDULE_CONTEXTS["renovate"], source)


@pytest.mark.parametrize("name", ["push", "merge_request_event", "schedule", "web"])
def test_without_a_schedule_variable_neither_renovate_nor_the_audit_runs_by_accident(name):
    """A schedule made without the variable is a normal full pipeline: no Renovate run in it."""
    held = jobs_in({}, name, changed=False)
    assert not held & {NIGHTLY, RENOVATE, RENOVATE_ALERT, AUDIT}


def test_renovate_never_runs_in_a_merge_request_or_a_branch_pipeline():
    for variables in ({}, *SCHEDULE_CONTEXTS.values()):
        for source in ("merge_request_event", "push"):
            assert not jobs_in(variables, source) & {RENOVATE, RENOVATE_ALERT}, (variables, source)


def test_the_audit_runs_in_a_merge_request_only_when_a_requirements_file_changed():
    assert AUDIT in jobs_in({}, "merge_request_event", changed=True)
    assert AUDIT not in jobs_in({}, "merge_request_event", changed=False)
    assert AUDIT not in jobs_in({}, "push", changed=True)
    rules = resolved(JOBS[AUDIT])["rules"]
    (changes,) = [r["changes"] for r in rules if "changes" in r]
    # A change of the job itself (.gitlab-ci.yml) runs it too: the job proves its own change.
    assert set(changes) == {"requirements*.txt", "app/requirements.txt", ".gitlab-ci.yml"}


def test_the_audit_keeps_its_json_result_as_an_artifact_and_its_exit_status():
    """night-watch reads reports/pip-audit.json; a finding still fails the job."""
    job = resolved(JOBS[AUDIT])
    assert job["artifacts"]["when"] == "always"
    assert job["artifacts"]["paths"] == ["reports/pip-audit.json"]
    text = script_text(job)
    assert "-f json -o reports/pip-audit.json" in text
    assert "exit $status" in text, "the exit status of pip-audit is kept"


def test_the_validator_runs_in_a_merge_request_that_changes_the_config_or_the_version():
    assert RENOVATE_VALIDATE in jobs_in({}, "merge_request_event", changed=True)
    assert RENOVATE_VALIDATE not in jobs_in({}, "merge_request_event", changed=False)
    assert RENOVATE_VALIDATE not in jobs_in({}, "push", changed=True)
    for variables in SCHEDULE_CONTEXTS.values():
        assert RENOVATE_VALIDATE not in jobs_in(variables, "schedule")
    (changes,) = [
        r["changes"] for r in resolved(JOBS[RENOVATE_VALIDATE])["rules"] if "changes" in r
    ]
    assert set(changes) == {"renovate.json", ".gitlab-ci.yml"}
    assert "renovate-config-validator --strict renovate.json" in script_text(
        JOBS[RENOVATE_VALIDATE]
    )


def test_the_renovate_job_is_a_plain_container_job_with_a_timeout_and_no_checkout():
    job = resolved(JOBS[RENOVATE])
    assert job["stage"] == "maintenance"
    assert job["timeout"] == "20m"
    assert job["variables"]["GIT_STRATEGY"] == "none"
    assert job["image"] == {"name": "$RENOVATE_IMAGE", "entrypoint": [""]}
    for key in ("tags", "services", "allow_failure"):
        assert key not in job, key
    text = str(job)
    for word in ("docker.sock", "privileged", "dind", "ytp-host"):
        assert word not in text, word
    assert script_text(job).splitlines()[-1] == "renovate"


def test_the_renovate_job_reads_its_token_from_the_masked_variable_and_never_writes_it_down():
    job = resolved(JOBS[RENOVATE])
    assert "RENOVATE_TOKEN" not in job["variables"]
    assert "$RENOVATE_TOKEN" in script_text(job)  # only the check that it is set
    assert "echo $RENOVATE_TOKEN" not in script_text(job)
    text = (REPO_ROOT / ".gitlab-ci.yml").read_text(encoding="utf-8")
    assert not re.search(r"RENOVATE_TOKEN\s*:", text), (
        "the token is a CI/CD variable, not in the file"
    )


def test_the_global_options_renovate_json_may_not_hold_are_set_by_the_job():
    variables = resolved(JOBS[RENOVATE])["variables"]
    assert variables["RENOVATE_PLATFORM"] == "gitlab"
    assert variables["RENOVATE_ENDPOINT"] == "$CI_API_V4_URL"
    assert variables["RENOVATE_REPOSITORIES"] == "$CI_PROJECT_PATH"
    assert variables["RENOVATE_ONBOARDING"] == "false"
    assert variables["RENOVATE_REQUIRE_CONFIG"] == "required"


def test_the_renovate_image_is_an_exact_version_and_never_latest():
    image = CI["variables"]["RENOVATE_IMAGE"]
    assert re.fullmatch(r"renovate/renovate:\d+\.\d+\.\d+", image), image


def test_a_failed_renovate_run_sends_the_same_message_as_the_nightly_runs_without_failing():
    job = resolved(JOBS[RENOVATE_ALERT])
    assert job["needs"] == [RENOVATE]
    assert [r["when"] for r in job["rules"]] == ["on_failure"]
    assert "scripts/ops/nightly_alert.py --always" in script_text(job).replace("\n", " ")
    assert "allow_failure" not in job


def test_the_audit_alerts_only_from_its_schedule_and_installs_the_pinned_tool():
    job = resolved(JOBS[AUDIT])
    assert "scripts/ops/nightly_alert.py" in "\n".join(job["after_script"])
    assert '"$YTP_AUDIT" = "1"' in "\n".join(job["after_script"]), "not for a merge request"
    assert "pip install -q -r requirements-audit.txt" in "\n".join(job["before_script"])
    assert "pip-audit -r app/requirements.txt" in script_text(job)
    assert job["timeout"] == "10m"
    pins = (REPO_ROOT / "requirements-audit.txt").read_text(encoding="utf-8")
    assert re.search(r"^pip-audit==\d+\.\d+\.\d+$", pins, re.MULTILINE)


def test_the_audit_never_waits_for_or_hides_the_network_run():
    assert resolved(JOBS[AUDIT])["needs"] == []
    assert AUDIT not in str(resolved(JOBS[NIGHTLY]))


def workflow_allows(variables: dict[str, str]) -> bool:
    """The first workflow rule that matches decides. Only the `=~` of the Renovate branches needs
    more than `condition_holds`: `$CI_COMMIT_BRANCH =~ /re/` is turned into a regular search."""
    branch = variables.get("CI_COMMIT_BRANCH", "")
    for rule in CI["workflow"]["rules"]:
        expression = re.sub(
            r"\$CI_COMMIT_BRANCH =~ /(.*?)/ ",
            lambda m: repr(bool(re.search(m.group(1).replace("\\/", "/"), branch))) + " ",
            rule["if"],
        )
        expression = expression.replace("$CI_COMMIT_BRANCH &&", repr(bool(branch)) + " &&")
        expression = expression.replace(
            "$CI_OPEN_MERGE_REQUESTS", repr(bool(variables.get("CI_OPEN_MERGE_REQUESTS")))
        )
        expression = expression.replace("$CI_COMMIT_TAG", "False")
        if condition_holds(expression, variables):
            return rule.get("when") != "never"
    return False


def test_a_renovate_branch_starts_one_pipeline_the_merge_request_one_and_not_a_push_one():
    push = {"CI_PIPELINE_SOURCE": "push", "CI_COMMIT_BRANCH": "renovate/python-image"}
    assert not workflow_allows(push)
    assert not workflow_allows({**push, "CI_OPEN_MERGE_REQUESTS": "1"})
    merge_request = {"CI_PIPELINE_SOURCE": "merge_request_event", "CI_COMMIT_BRANCH": ""}
    assert workflow_allows(merge_request)
    # other branches keep their push pipeline while no merge request is open
    other = {"CI_PIPELINE_SOURCE": "push", "CI_COMMIT_BRANCH": "sj/155-renovate"}
    assert workflow_allows(other)
    assert not workflow_allows({**other, "CI_OPEN_MERGE_REQUESTS": "1"})
