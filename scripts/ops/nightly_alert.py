#!/usr/bin/env python3
"""nightly_alert.py: tell the owner that a scheduled run failed (#106, #155).

Run by the `test:nightly-network` job in its `after_script`, where GitLab sets `CI_JOB_STATUS`.
It does nothing unless that is `failed`, and it never fails itself (the job's own result must
stay what the tests said). The message goes through the app's alert sender (`ytp.alerts`, ntfy or
a webhook), so it works like the watchdog's alerts:

* `NIGHTLY_ALERT_URL`    where to send it: an ntfy topic URL or a webhook; a secret, so it is a
                         masked CI/CD variable. Empty = no message (GitLab's own pipeline-failure
                         email to the schedule's owner is the fallback).
* `NIGHTLY_ALERT_FORMAT` `ntfy` (default) or `webhook`.
* `NIGHTLY_ALERT_TOKEN`  optional bearer token.

The message names the project, the pipeline and the job address. It carries no output of the
tests. Usage (from the repository root):

    PYTHONPATH=app python3 scripts/ops/nightly_alert.py [--dry-run]

The other scheduled runs (#155: the nightly dependency audit, the weekly Renovate run) use the
same path with their own words and the same variables:

    --title TEXT   the message's title (default: the nightly network run's)
    --what TEXT    what failed, one sentence (default: the nightly network run's)
    --always       send without looking at `CI_JOB_STATUS`: for a job that only runs when another
                   one failed (`renovate:alert`); the message then names the pipeline, not the job

`--dry-run` prints what would be sent and sends nothing. Only the standard library is needed.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping
from datetime import UTC, datetime

TITLE = "Nightly network tests failed"


WHAT = (
    "the nightly run against the real internet failed (a source, YouTube or a podcast feed "
    "changed, or is down)."
)


def build_message(env: Mapping[str, str], what: str = WHAT, always: bool = False) -> str:
    lines = [f"{env.get('CI_PROJECT_NAME', 'youtube-premium')}: {what}"]
    if not always:
        lines.append(f"Job: {env.get('CI_JOB_URL', '(unknown)')}")
    lines += [
        f"Pipeline: {env.get('CI_PIPELINE_URL', '(unknown)')}",
        "Nothing is blocked: merge requests are not affected.",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="print the message, send nothing")
    parser.add_argument("--title", default=TITLE, help="the title of the message")
    parser.add_argument("--what", default=WHAT, help="what failed, one sentence")
    parser.add_argument(
        "--always", action="store_true", help="send without looking at CI_JOB_STATUS"
    )
    args = parser.parse_args(argv)
    env = os.environ if env is None else env

    if not args.always and env.get("CI_JOB_STATUS", "failed") != "failed":
        print("the run did not fail: no alert")
        return 0
    message = build_message(env, args.what, args.always)
    url = env.get("NIGHTLY_ALERT_URL", "").strip()
    if args.dry_run or not url:
        print(message)
        print("(dry run)" if args.dry_run else "NIGHTLY_ALERT_URL is not set: nothing sent")
        return 0

    from ytp.alerts import Alert, Alerter  # needs PYTHONPATH=app

    try:
        alerter = Alerter(
            url,
            env.get("NIGHTLY_ALERT_TOKEN", ""),
            env.get("NIGHTLY_ALERT_FORMAT", "ntfy").strip() or "ntfy",
            timeout=10.0,
            retry_pauses=(5.0, 20.0),
        )
    except ValueError as error:
        print(f"the alert target is not usable: {error}", file=sys.stderr)
        return 0
    alerter.notify(
        Alert(
            "nightly_failed",
            args.title,
            message,
            datetime.now(UTC).replace(microsecond=0).isoformat(),
            urgent=False,
            priority="high",
            tags="warning",
        )
    )
    alerter.close(wait=60.0)
    print("alert sent" if alerter.sent else "the alert could not be delivered (see the job log)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
