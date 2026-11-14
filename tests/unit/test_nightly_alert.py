"""scripts/ops/nightly_alert.py: the message that says the nightly network run failed (#106)."""

from __future__ import annotations

import importlib.util
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.helpers.fake_alert_target import FakeAlertTarget

REPO_ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "nightly_alert", REPO_ROOT / "scripts" / "ops" / "nightly_alert.py"
)
assert spec is not None
assert spec.loader is not None
nightly_alert = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nightly_alert)

CI = {
    "CI_PROJECT_NAME": "youtube-premium",
    "CI_JOB_URL": "http://gitlab.lan/web-projects/youtube-premium/-/jobs/42",
    "CI_PIPELINE_URL": "http://gitlab.lan/web-projects/youtube-premium/-/pipelines/7",
}


@pytest.fixture
def target() -> Iterator[FakeAlertTarget]:
    server = FakeAlertTarget().start()
    yield server
    server.stop()


def test_a_failed_run_sends_one_message_that_names_the_job_and_the_pipeline(target, capsys):
    env = {**CI, "CI_JOB_STATUS": "failed", "NIGHTLY_ALERT_URL": target.url}
    assert nightly_alert.main([], env) == 0
    assert target.wait_for(1)
    (got,) = target.received
    body = got["body"].decode()
    assert CI["CI_JOB_URL"] in body
    assert CI["CI_PIPELINE_URL"] in body
    assert got["headers"]["title"] == "Nightly network tests failed"
    # worth a message, not a night-time alarm: not "urgent", and not the green check mark
    assert got["headers"]["priority"] == "high"
    assert got["headers"]["tags"] == "warning"
    assert "alert sent" in capsys.readouterr().out
    assert len(target.received) == 1


def test_the_bearer_token_and_the_webhook_format_are_passed_on(target):
    env = {
        **CI,
        "CI_JOB_STATUS": "failed",
        "NIGHTLY_ALERT_URL": target.url,
        "NIGHTLY_ALERT_FORMAT": "webhook",
        "NIGHTLY_ALERT_TOKEN": "tok",
    }
    assert nightly_alert.main([], env) == 0
    assert target.wait_for(1)
    assert target.received[0]["headers"]["authorization"] == "Bearer tok"
    (payload,) = target.json_bodies()
    assert payload["event"] == "nightly_failed"
    assert CI["CI_JOB_URL"] in payload["message"]


@pytest.mark.parametrize("status", ["success", "canceled", "running"])
def test_a_run_that_did_not_fail_sends_nothing(target, status, capsys):
    env = {**CI, "CI_JOB_STATUS": status, "NIGHTLY_ALERT_URL": target.url}
    assert nightly_alert.main([], env) == 0
    assert target.received == []
    assert "no alert" in capsys.readouterr().out


def test_without_a_target_nothing_is_sent_and_the_job_result_is_left_alone(capsys):
    assert nightly_alert.main([], {**CI, "CI_JOB_STATUS": "failed"}) == 0
    out = capsys.readouterr().out
    assert "NIGHTLY_ALERT_URL is not set" in out
    assert CI["CI_JOB_URL"] in out


def test_a_target_that_is_not_an_http_address_does_not_fail_the_script(capsys):
    env = {**CI, "CI_JOB_STATUS": "failed", "NIGHTLY_ALERT_URL": "ntfy.sh/topic"}
    assert nightly_alert.main([], env) == 0
    assert "not usable" in capsys.readouterr().err


def test_a_dry_run_prints_the_message_and_sends_nothing(target, capsys):
    env = {**CI, "CI_JOB_STATUS": "failed", "NIGHTLY_ALERT_URL": target.url}
    assert nightly_alert.main(["--dry-run"], env) == 0
    assert target.received == []
    out = capsys.readouterr().out
    assert "(dry run)" in out
    assert target.url not in out  # the topic URL is a secret
