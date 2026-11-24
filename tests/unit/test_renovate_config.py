"""renovate.json (#155): the owner's rules, and that its patterns still find what they name.

Renovate reads the file from main only, so a typo or a renamed variable would silently stop the
updates. These tests run the file's regular expressions against the real files of the repository.
`renovate-config-validator --strict` (the job `renovate:validate`) checks the schema; this checks
the decisions and the matching.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG: dict[str, Any] = json.loads((REPO_ROOT / "renovate.json").read_text(encoding="utf-8"))
CI_TEXT = (REPO_ROOT / ".gitlab-ci.yml").read_text(encoding="utf-8")
ENV_TEXT = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
# options that only the self-hosted run may set: in renovate.json they are ignored or refused
GLOBAL_ONLY = {
    "platform",
    "endpoint",
    "token",
    "repositories",
    "onboarding",
    "requireConfig",
    "gitAuthor",
    "dryRun",
    "autodiscover",
}


def walk(node: Any):
    """Every dict of the config, however deep."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from walk(item)


def js_regex(pattern: str) -> re.Pattern[str]:
    """Renovate's JavaScript patterns in Python: `/body/` and `(?<name>`."""
    if pattern.startswith("/") and pattern.endswith("/"):
        pattern = pattern[1:-1]
    return re.compile(pattern.replace("(?<", "(?P<"))


def tracked_files() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout
    return out.splitlines()


def rule_for(name: str) -> dict[str, Any]:
    (found,) = [
        r
        for r in CONFIG["packageRules"]
        if name in r.get("matchPackageNames", []) or name in r.get("matchDepNames", [])
    ]
    return found


# --- the owner's rules -----------------------------------------------------------------------


def test_nothing_is_ever_merged_by_renovate():
    for node in walk(CONFIG):
        assert node.get("automerge", False) is False
        assert node.get("platformAutomerge", False) is False
    assert CONFIG["automerge"] is False


def test_an_update_waits_14_days_and_a_version_too_young_is_not_proposed_at_all():
    assert CONFIG["minimumReleaseAge"] == "14 days"
    assert CONFIG["internalChecksFilter"] == "strict"


def test_only_yt_dlp_is_exempt_from_the_wait_and_it_gets_its_own_merge_request_first_in_line():
    exempt = [r for r in CONFIG["packageRules"] if r.get("minimumReleaseAge") == "0 days"]
    assert exempt == [rule_for("yt-dlp")]
    rule = exempt[0]
    assert rule["matchPackageNames"] == ["yt-dlp"]
    assert rule["groupName"] is None
    assert rule["prPriority"] > 0


def test_minor_and_patch_updates_share_one_merge_request_and_majors_do_not():
    (group,) = [r for r in CONFIG["packageRules"] if "matchUpdateTypes" in r]
    assert group["matchUpdateTypes"] == ["minor", "patch"]
    assert group["groupName"]
    assert not any(
        "major" in r.get("matchUpdateTypes", []) and r.get("groupName") for r in walk(CONFIG)
    )


def test_the_queue_is_limited_in_total_and_per_hour_and_branches_have_their_prefix():
    assert CONFIG["prConcurrentLimit"] == 5
    assert CONFIG["prHourlyLimit"] == 2
    assert CONFIG["branchPrefix"] == "renovate/"
    assert CONFIG["rebaseWhen"] == "conflicted", (
        "each rebase would cost a pipeline on the serial runner"
    )


def test_versions_stay_pinned_and_the_dashboard_is_on():
    assert CONFIG["rangeStrategy"] == "pin"
    assert CONFIG["pinDigests"] is False
    assert CONFIG["dependencyDashboard"] is True


def test_the_options_only_the_run_may_set_are_not_in_the_file():
    for node in walk(CONFIG):
        assert not GLOBAL_ONLY & node.keys()


def test_the_file_holds_no_secret_or_address():
    text = (REPO_ROOT / "renovate.json").read_text(encoding="utf-8")
    for word in ("token", "password", "http://", "192.168", "${"):
        assert word not in text.lower(), word


def test_the_vpn_gateway_and_the_torrent_client_never_share_a_merge_request():
    rule = next(r for r in CONFIG["packageRules"] if "qmcgaw/gluetun" in r.get("matchDepNames", []))
    assert rule["groupName"] is None
    assert "lscr.io/linuxserver/qbittorrent" in rule["matchDepNames"]


def test_the_python_image_of_the_dockerfile_and_of_the_ci_move_together():
    rule = rule_for("python")
    assert rule["groupName"] == "python image"
    assert rule["matchDatasources"] == ["docker"]
    assert "FROM python:" in (REPO_ROOT / "app/Dockerfile").read_text(encoding="utf-8")


def test_a_tag_without_a_release_date_is_not_held_back_for_ever():
    """Renovate 44 holds a release without a date until it has one: for Docker it never comes."""
    (rule,) = [r for r in CONFIG["packageRules"] if "minimumReleaseAgeBehaviour" in r]
    assert rule["matchDatasources"] == ["docker"]
    assert rule["minimumReleaseAgeBehaviour"] == "timestamp-optional"
    assert not any("minimumReleaseAgeBehaviour" in r for r in [CONFIG]), "never for everything"


# --- the patterns find what they name ------------------------------------------------------------


def test_the_pip_pattern_matches_every_requirements_file_and_nothing_else():
    pattern = js_regex(CONFIG["pip_requirements"]["managerFilePatterns"][0])
    tracked = tracked_files()
    found = {f for f in tracked if pattern.search(f)}
    expected = {f for f in tracked if re.fullmatch(r"(app/)?requirements(-[a-z]+)?\.txt", f)}
    assert found == expected
    assert {"app/requirements.txt", "requirements-app.txt", "requirements-audit.txt"} <= found


def ci_manager() -> dict[str, Any]:
    return next(m for m in CONFIG["customManagers"] if "gitlab-ci" in m["managerFilePatterns"][0])


def env_manager() -> dict[str, Any]:
    return next(m for m in CONFIG["customManagers"] if "env" in m["managerFilePatterns"][0])


def test_the_custom_managers_look_at_exactly_the_files_that_hold_the_annotations():
    assert js_regex(ci_manager()["managerFilePatterns"][0]).search(".gitlab-ci.yml")
    assert js_regex(env_manager()["managerFilePatterns"][0]).search(".env.example")
    assert {m["customType"] for m in CONFIG["customManagers"]} == {"regex"}


def ci_matches() -> list[dict[str, str | None]]:
    pattern = js_regex(ci_manager()["matchStrings"][0])
    return [m.groupdict() for m in pattern.finditer(CI_TEXT)]


def test_every_image_variable_of_the_ci_is_found_with_its_name_tag_and_digest():
    found = {m["depName"]: m for m in ci_matches()}
    assert set(found) == {
        "python",
        "docker",
        "zricethezav/gitleaks",
        "renovate/renovate",
        "selenium/standalone-chrome",
    }
    variables = {k: v for k, v in __import__("yaml").safe_load(CI_TEXT)["variables"].items()}
    for key in (
        "PYTHON_IMAGE",
        "DOCKER_CLI_IMAGE",
        "GITLEAKS_IMAGE",
        "SELENIUM_IMAGE",
        "RENOVATE_IMAGE",
    ):
        image = variables[key].strip()
        name, _, tag = image.partition("@")[0].rpartition(":")
        assert found[name]["currentValue"] == tag, key
        if "@" in image:
            assert found[name]["currentDigest"] == image.partition("@")[2], key
        else:
            assert found[name]["currentDigest"] is None, key


def test_no_image_variable_of_the_ci_lacks_its_annotation():
    """A new `..._IMAGE` variable without the `# renovate:` line would never be updated."""
    variables = re.findall(r"^  ([A-Z_]+_IMAGE):", CI_TEXT, re.MULTILINE)
    assert len(variables) == len(ci_matches()) == 5


def test_renovate_follows_its_own_version_by_the_npm_package_because_docker_has_no_dates():
    found = next(m for m in ci_matches() if m["depName"] == "renovate/renovate")
    assert found["datasource"] == "npm"
    assert found["packageName"] == "renovate"
    assert found["versioning"] == "semver"
    assert found["currentDigest"] is None


def test_the_image_tags_of_the_env_example_are_found_with_their_image_and_tag():
    pattern = js_regex(env_manager()["matchStrings"][0])
    found = {m["depName"]: m["currentValue"] for m in pattern.finditer(ENV_TEXT)}
    assert found == {
        "qmcgaw/gluetun": "v3.41.3",
        "lscr.io/linuxserver/qbittorrent": "5.3.0_v2.1.2-ls485",
        "caddy": "2.10.2",
    }
    tags = re.findall(r"^([A-Z_]+_TAG)=", ENV_TEXT, re.MULTILINE)
    assert len(tags) == len(found), "every ..._TAG needs its '# renovate:' line"


def test_the_image_names_in_the_annotations_are_the_ones_the_compose_file_uses():
    compose = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    for name in ("qmcgaw/gluetun", "lscr.io/linuxserver/qbittorrent", "caddy"):
        assert f"image: {name}:${{" in compose, name


def test_the_qbittorrent_tag_format_is_read_by_the_version_rule():
    (rule,) = [r for r in CONFIG["packageRules"] if "versioning" in r]
    assert rule["matchDepNames"] == ["lscr.io/linuxserver/qbittorrent"]
    assert rule["versioning"].startswith("regex:")
    pattern = js_regex(rule["versioning"].removeprefix("regex:"))
    for tag, parts in {
        "5.3.0_v2.1.2-ls485": ("5", "3", "0", "2.1.2", "485"),
        "5.3.0_v2.1.3-ls489": ("5", "3", "0", "2.1.3", "489"),
    }.items():
        match = pattern.fullmatch(tag)
        assert match, tag
        assert match.groups() == parts
    assert not pattern.fullmatch("latest")
    assert not pattern.fullmatch("5.3.0")
