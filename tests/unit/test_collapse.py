"""The one disclosure helper (#139) in node: aria-expanded and hidden, and no animation under
`prefers-reduced-motion: reduce`."""

from __future__ import annotations

import json
import subprocess

import pytest

from tests.helpers.node import NODE, needs_node
from ytp.web import STATIC_DIR

pytestmark = pytest.mark.unit

HARNESS = STATIC_DIR.parents[2] / "tests" / "helpers" / "collapse_smoke.js"


def run() -> dict:
    result = subprocess.run(
        [NODE or "node", str(HARNESS), str(STATIC_DIR)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
def test_the_helper_animates_open_and_close_and_sets_the_accessible_state():
    out = run()["animated"]
    assert out["openHidden"] is False
    assert out["openExpanded"] == "true"
    assert out["openHeight"] == "120px"
    assert out["openTimers"] == 1
    assert out["openDuration"] == 180
    assert out["idleTimers"] == 1, "a re-render must not restart the animation"
    assert out["afterOpenHeight"] == "", "the height returns to auto after the animation"
    assert out["closeHiddenBefore"] is False
    assert out["closeExpanded"] == "false"
    assert out["closeTimers"] == 1
    assert out["closeHiddenAfter"] is True
    assert out["closeInert"] is True, (
        "a closed panel is unreachable for the keyboard and screen readers"
    )


@needs_node
def test_reduced_motion_switches_at_once_without_an_animation():
    out = run()["reduced"]
    assert out["openHidden"] is False
    assert out["openExpanded"] == "true"
    assert out["openTimers"] == 0
    assert out["closeHiddenBefore"] is True
    assert out["closeExpanded"] == "false"
    assert out["closeInert"] is True
