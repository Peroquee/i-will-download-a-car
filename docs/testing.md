# Testing strategy

Every feature ships with tests at each level that applies to it. A test's level
is its folder; `tests/conftest.py` tags it automatically and refuses tests
placed anywhere else.

| Level | Folder | Question it answers | Needs | Runs on |
|---|---|---|---|---|
| unit | `tests/unit/` | Does this piece of logic or config do what it says, in isolation? | nothing (stubs, fake dirs) | any runner, every push |
| ui | `tests/ui/` | Does a real browser see and do what a person would? | Robot Framework + SeleniumLibrary, a Chrome (CI: a pinned Selenium service) | shared runner (`test:ui`), every merge request |
| integration | `tests/integration/` | Do two real components agree (our files + Compose CLI; later app + SQLite, app + qBittorrent API)? | the component under test | any runner (`docker compose` CLI only so far) |
| smoke | `tests/smoke/` | Is this host or stack alive at all? Fast gate before slower tests. | Docker daemon | `ytp-host` runner (gated, see below); `make smoke-host` on the media VM |
| system | `tests/system/` | Does the real thing behave correctly end to end, black-box? | Docker daemon, `/dev/net/tun` | `ytp-host` runner (gated) |
| regression | `tests/regression/` | Has a fixed bug or a deliberate decision come back? | varies | `ytp-host` runner (gated) |

Cross-cutting markers, combinable with any level:

- `security`: guards a ground rule (VPN-only traffic, LAN-only, no secrets in git). `pytest -m security` must always pass.
- **UI tests are Robot Framework, in `tests/ui/robot/`** (#106). `tests/ui/test_c60_ui_robot.py` starts the
  app in the pytest process (stand-ins for YouTube, downloads and the search sources) and runs the suites
  with Robot against a real Chrome. In CI (`test:ui`) the browser is a **pinned `selenium/standalone-chrome`
  service** next to the job; the runner starts it, so there is no `docker.sock` and no privileged dind.
  The app listens on all addresses (`YTP_UI_BIND`) and the browser reaches it under the job container's
  address (`YTP_UI_HOST`, `YTP_UI_SELENIUM_URL`). Locally: install `requirements-ui.txt`, have `chromium` and
  `chromedriver` on `PATH`, then `YTP_UI_TESTS=1 pytest tests/ui` or `make test-ui`
  (`YTP_UI_ROBOT_ARGS="--suite '11 Auth Security'"` runs one suite). Reports land in `reports/robot/`.
  To update Chrome, change `SELENIUM_IMAGE` in `.gitlab-ci.yml` (tag and digest together) and let the pipeline
  run; `tests/ui/lib/ytpbrowser.py` is the only place that knows how Chrome is started.
- The Playwright "c43" browser checks (a Docker image started by hand on the VM) are gone: all 41 checks are
  Robot cases now and run in CI (see "UI tests: one technology" below). The tag `c43` on those cases marks
  them (`YTP_UI_ROBOT_ARGS="--include c43"` runs just those).
- The browser-side tests in `test_web_ui.py` (about 110, including the dashboard smoke test) need `node`: `test:unit` installs Debian's 18 series; in CI they **fail** if it is missing, locally they skip with a loud reason.
- Tests that build real git repositories (`test_autodeploy.py`) need `git`: the `test:unit` job installs it (Debian's 2.39 series) and the tests **fail** in CI if it is missing; locally they skip with a loud reason.
- `compose`, `docker`, `tun`, `network`: required capabilities. Missing ones **skip with a reason** locally and **fail** in CI (`REQUIRE_CAPABILITIES=1`), so a broken runner can't produce a green pipeline.
- `slow`: more than ~10 s.
- `nightly`: part of the nightly network run (#106, see "Where the tests run"): live APIs and real YouTube, gentle, no real downloads. Only for `network` tests that need no Docker, no VPN and no torrent client (`tests/unit/test_pipeline.py` refuses the marker on anything else).

### Pipeline speed (#143)

A merge request's pipeline takes the slowest of its jobs, not their sum, and aims at about five
minutes:

- **`test:ui` and `test:integration` start with `test:unit`** (`needs: []`), they do not wait for it.
- **`test:unit` runs on two nodes, each in ONE process** (`parallel: 2`, no xdist): the job container may use only
  1.2 GB (`memory.max` of the runner) and one process over every unit test peaks at about 1.5 GB (every test
  that builds the whole app leaves a few ten MB behind; two xdist workers in one container need twice that, and
  were killed by the out-of-memory killer). GitLab starts one job per node and sets `CI_NODE_INDEX` and
  `CI_NODE_TOTAL`; `tests/conftest.py` then keeps only the node's share of the test FILES
  (`tests/helpers/ci_split.py`): a file stays whole on one node, so the tests of a file share their module
  state and fixtures as always, and the order inside a file is unchanged. The files are placed heaviest first on
  the lightest node, by their measured memory growth (`tests/helpers/ci_split_weights.json`; a new file counts
  as 8 MB, so a stale table makes the split a little uneven and never loses a test). Without the variables
  (a local run) everything runs. `tests/unit/test_ci_split.py` proves over the real collection that every test
  runs on exactly one node for 2 to 6 nodes, that a broken pair of variables is an error and not "everything".
  The tests are independent (own temporary folders and ports, no shared files). When the table gets old, measure
  again: one process, per file the growth of the RSS (a ten-line pytest plugin), and put the numbers in the file.
- **The app stops in milliseconds.** Between the graceful shutdown of #117 and #143 every test that
  replaced `app.state.<worker>` with a double (or the worker's `wake`) waited five seconds for the REAL
  worker thread's idle timeout: 128 tests, about 11 minutes of the unit job. Shutdown now stops the
  worker a thread runs (`WorkerThread.worker`) and sets its event directly, so a double cannot hide a
  worker. `tests/unit/test_shutdown_speed.py` keeps it that way: the app stops in under a second also
  with doubles, and every thread the app starts must be dead after the stop (a new loop that is not
  woken fails there). When a test's setup or teardown takes five seconds again, look for a loop that ignores
  the stop first (`pytest --durations=30`).
- **A hung unit job cannot hold the runner.** `test:unit` has `timeout: 30m` (the run takes 4-6 minutes) and is not
  retried after a timeout (the default retry covers it, and a second 30 minutes would hold the serial runner
  too); both apply to every node. The log of each node prints the **job container's** memory limit
  (`/sys/fs/cgroup/memory.max`, 1200 MiB on the runner today, not the host's 4 GB) and peak (`memory.peak`)
  before the tests and, after them, "node i of n, peak memory in bytes" with the peak, the `anon` and `file` memory
  of the end of the run and the `oom_kill` count (read in the script, not in an `after_script`, which runs in a
  fresh control group). `memory.peak` counts the page cache too, which fills up to the limit and is given back
  when needed, so it can read "the limit" on a healthy node: the `anon` line (what the processes hold; measured
  locally at the time of the split: node 1 about 0.77 GB, node 2 about 0.91 GB) and `oom_kill 0` are the ones to
  watch. If a node comes near the limit, move weight in the table or add a node.
- Peak memory and the timings of the jobs are in the merge request of #143; the runner (4 GB, 3 jobs)
  holds the unit job (about 1 GB), the UI job (Chrome and the app, about 1.5 GB) and the small jobs.

### Where the tests run (#106)

| Where | When | What | Why there |
|---|---|---|---|
| **Merge-request pipeline** (shared runner) | every push and merge request | lint, `tests/unit`, `tests/ui` (Robot + the pinned Selenium service), `tests/integration` | needs nothing from a host; fast; blocks a merge when red |
| **Nightly network run** (`test:nightly-network`, shared runner) | once a night, GitLab pipeline schedule | the tests marked `nightly`: every search source against its real API (one search each, plus one metadata lookup for the sources whose hits become a plan), the YouTube probe, a channel's listing, the channel RSS feed, the yt-dlp traits, a podcast feed and its cover | they need the real internet, so they cannot be in a merge request (they would fail for reasons outside the code) and a source that changes its API should be noticed within a day |
| **Dependency audit** (`audit:pip`, shared runner) | once a night, GitLab pipeline schedule; and in a merge request that changes a requirements file | `pip-audit` on the pinned runtime dependencies of the app (`app/requirements.txt`) against PyPI's advisory database | a new advisory is found without a commit; in a merge request it keeps a vulnerable pin out (#155) |
| **Renovate** (`renovate`, shared runner) | once a week, GitLab pipeline schedule | opens merge requests for newer dependencies and images (`renovate.json`); never merges | updates are noticed and tested like any change, the pipeline of each merge request is the gate (#155) |
| **App VM only** (`ytp-host` runner, `make test-system`, by hand) | before a release, or when the VM runner exists | smoke, system and regression tests: Docker, `/dev/net/tun`, qBittorrent, the VPN, the proxy, Jellyfin, the real-size downloads (`test_c91`: 47 MB; the podcast episode of `test_c34`), the many-call YouTube tests (`test_c20_channel_listing`: every spelling of a channel, a whole poll) | they need the daemon, the tunnel or a lot of traffic; the shared runner has no Docker rights and no VPN on purpose |

The nightly run never runs a torrent or VPN test: the runner goes out through its own (home) address
and a torrent test would need the tunnel. It is **gentle on purpose**: once a night, tests one after the
other, one search per source and each source within its own rate limit (`SourceSpec.rate_limit_per_second`),
a pause between tests, nothing downloaded in real size. It never blocks a merge request: its job exists only
in a pipeline with `YTP_NIGHTLY=1` (a schedule, or "Run pipeline" by hand), and in such a pipeline **every
other job is switched off**, so a red nightly run is always about the real internet.

**Set-up in GitLab (once, by the project maintainer).** The repository cannot create these:

1. *Build > Pipeline schedules > New schedule*: description `Nightly network tests`, an odd minute at night
   (for example `17 3 * * *`), the project's time zone, target branch `main`, **variable `YTP_NIGHTLY` = `1`**,
   active. (Without the variable a schedule is just a normal full pipeline.)
2. *Settings > CI/CD > Variables* (all optional, for the message on a failure; without them GitLab's own
   "pipeline failed" email to the schedule's owner is the only notice):
   - `NIGHTLY_ALERT_URL`: where to send it (the stack's own ntfy server works, [ntfy.md](ntfy.md#5-the-ci-nightly-and-the-other-scheduled-pipelines-optional)), an ntfy topic URL or a webhook (the same kind of address as the
     watchdog's `ALERT_URL`, possibly another topic). **Masked** (it works like a password).
   - `NIGHTLY_ALERT_FORMAT`: `ntfy` (default) or `webhook`.
   - `NIGHTLY_ALERT_TOKEN`: a bearer token, if the target wants one. Masked.
3. Try it once: *Build > Pipelines > Run pipeline* on `main` with the variable `YTP_NIGHTLY` = `1` (or the
   same through the API).

**A red nightly run** means a source, YouTube or a feed answers differently from what the code expects (or is
down for a while, or YouTube refuses the runner's address). Look at the job log; the test names say which
source. Re-run by hand before acting: a source that is only briefly down passes again. The message
(`scripts/ops/nightly_alert.py`, sent through the app's own alert sender, `ytp.alerts`) names the job and
pipeline and carries no test output; it has priority "high", not "urgent": worth a look in the morning, not a
night-time alarm.

**To add a test to the nightly run:** put it in `tests/system/`, give it `pytest.mark.network` (and the
`YTP_NETWORK_TESTS` gate like its neighbours) and `pytest.mark.nightly`; keep it to one or two requests per
source and no real download. `tests/unit/test_pipeline.py` refuses the marker on a module that mentions
Docker, the tunnel, qBittorrent, Gluetun, magnet links, `slow` or the Pirate Bay source.

### Dependency updates and the nightly audit (#155)

Two more scheduled pipelines exist next to the nightly network run. Each has **one variable and runs one job and
nothing else** (every other job is switched off in it, so the three never hide each other):

| Schedule | Variable | Job | When (project time zone Europe/Berlin) |
|---|---|---|---|
| Nightly network tests (#106) | `YTP_NIGHTLY=1` | `test:nightly-network` | `17 3 * * *` |
| Dependency audit | `YTP_AUDIT=1` | `audit:pip` | `43 2 * * *` |
| Renovate | `YTP_RENOVATE=1` | `renovate` (and `renovate:alert` if it failed) | `0 4 * * 1`, Monday |

The runner is shared and runs one job at a time: the audit takes about a minute, the Renovate job has a 20 minute
timeout, and the times above keep them apart from the network run (30 minutes at most).

**The audit.** `audit:pip` installs `pip-audit` (pinned in `requirements-audit.txt`) and checks `app/requirements.txt`, where
everything is pinned exactly. Every night it can turn red because an advisory was published for a version we pin, without any
commit. Then read the job log: it names the package, the advisory (CVE or PYSEC id) and the fixed version. Bump that pin in an
ordinary merge request (Renovate may have one open already). A red audit sends the same kind of message as the network run
(`scripts/ops/nightly_alert.py`, `NIGHTLY_ALERT_URL`); it also runs in a merge request that changes a requirements file, where
it blocks the merge. It is deliberately **not** in every merge request: one new advisory would turn all open ones red.
An audit that fails without naming an advisory could not reach PyPI; run it again by hand.

**Renovate** (open source, the `renovate/renovate` image, pinned to an exact version in `RENOVATE_IMAGE` of `.gitlab-ci.yml`) reads
`renovate.json` from `main` and opens merge requests from branches `renovate/...`. It never merges and has no automerge:
every merge request goes through the normal pipeline and the usual review. The rules, in short:

- **What it watches:** every `requirements*.txt` and `app/requirements.txt`; the `FROM` of `app/Dockerfile`; the images in the
  variables of `.gitlab-ci.yml` (`PYTHON_IMAGE`, `DOCKER_CLI_IMAGE`, `GITLEAKS_IMAGE`, `SELENIUM_IMAGE`, `RENOVATE_IMAGE`; the line
  `# renovate: datasource=...` above each tells it what the value is); the image tags in `.env.example` (`GLUETUN_TAG`, `QBITTORRENT_TAG`,
  `CADDY_TAG`, with the same kind of line). Pins stay pins (exact versions; the Selenium image keeps its digest).
- **Waiting:** a new version is only proposed 14 days after its release. **yt-dlp is the exception:** no waiting, its own merge request,
  first in the queue, because a new release often fixes downloads after a YouTube change. A Docker tag that its registry gives no
  release date passes at once (Renovate would otherwise hold it for ever); a tag with a date still waits. Renovate's own version is
  followed through the npm package of the same version, which has dates.
- **Grouping:** all minor and patch updates in one merge request a week ("weekly minor and patch updates"); every major update, the
  python image (`app/Dockerfile` and `PYTHON_IMAGE` together, always the `-slim-bookworm` variant) and the VPN gateway and qBittorrent
  tags each in a merge request of their own.
- **Limits:** at most 5 open Renovate merge requests and at most 2 new ones per hour. The first run (or a busy week) therefore opens two,
  and the rest wait in the dashboard as "rate-limited"; run the schedule again by hand an hour later to get the next two. A merge request
  is only rebased when it conflicts, not each time `main` moves: every push costs a pipeline of about 6 minutes on the serial runner.
  A Renovate branch starts **one** pipeline, the merge-request one (a push pipeline for `renovate/` branches is switched off in `workflow:`).
- **Merging:** each merge request is reviewed on its own. A bump of a version that some test pins as text (for example
  `tests/unit/test_app_image.py` pins the python base image) turns its pipeline red: fix that in the same merge request. For the VPN
  gateway and qBittorrent read the release notes and run `make test-system` on the VM first (docs/operations.md).
- **What it does not watch:** the `apt` pins in the unit job (`git=1:2.39.*`, `nodejs=18.*`) and the packages inside the images
  (ffmpeg): apt is not something Renovate follows. No `GITHUB_COM_TOKEN` is set, so the merge requests carry fewer release notes.

**How to read the dashboard.** Renovate keeps one issue, *Dependency Dashboard*, in the project's issues. It lists the open merge
requests, the updates that wait ("Pending Status Checks": younger than 14 days), the ones held back by the rate limit, and the
dependencies it found. A checkbox next to an entry makes Renovate open or rebase that merge request at its next run. The
last section ("Detected dependencies") is the quickest check that all files above are seen. An error is at the top of the issue.

**Set-up in GitLab (once, by the project owner).** The repository cannot create these, and nobody else needs the token's value:

1. *Settings > Access tokens > Add new token* (the project's, not a personal or group token): name `renovate`, role **Developer**,
   scopes **`api`** and **`write_repository`**, the longest expiry offered (at most one year; note the date in your calendar). Copy the token.
2. *Settings > CI/CD > Variables > Add variable*: key `RENOVATE_TOKEN`, the token as value, **Masked** and **Protected** ticked, *Expand
   variable reference* off. Protected means only pipelines of a protected branch (`main`) get it, which is why Renovate only runs
   from the schedule on `main`.
3. *Build > Pipeline schedules > New schedule* twice (target branch `main`, time zone Europe/Berlin, active):
   `Renovate weekly`, `0 4 * * 1`, variable `YTP_RENOVATE` = `1`; and `Dependency audit nightly`, `43 2 * * *`, variable `YTP_AUDIT` = `1`.
   (Without the variable a schedule is just a normal full pipeline.)
4. Try it once: *Build > Pipelines > Run pipeline* on `main` with the variable `YTP_RENOVATE` = `1` and **`RENOVATE_DRY_RUN` = `full`**:
   Renovate only logs what it would do. Read the job log (the token is masked), then run it again without `RENOVATE_DRY_RUN`.
   The same with `YTP_AUDIT` = `1` for the audit.

**Rotate the token** before it expires (the job fails and sends the message "Renovate failed" when it has): *Settings > Access tokens*,
create a new token as in step 1, replace the value of `RENOVATE_TOKEN` (*Settings > CI/CD > Variables > Edit*), run the schedule once by
hand, then revoke the old token. The new value never appears in a chat, a merge request or a file.

**Pause Renovate:** *Build > Pipeline schedules*, switch the Renovate schedule off (it keeps its settings; switch it on again to resume).
Open merge requests stay and can be merged or closed as usual. To stop it for good, close its merge requests and delete the schedule.
To pause only one dependency, add a package rule with `"enabled": false` for it in `renovate.json`.

**Change a rule:** edit `renovate.json` in a merge request. The job `renovate:validate` checks it (`renovate-config-validator --strict`)
when the file or `.gitlab-ci.yml` changes; the change counts from the next run, as Renovate reads the file on `main`.
`tests/unit/test_renovate_config.py` pins the decisions above and runs the file's patterns against the real files.

**Update Renovate itself:** the `RENOVATE_IMAGE` line is updated by Renovate like the others (14 days, one merge request in the weekly group).

**Using this in another project (the pattern).** Three parts differ from project to project, the rest is copied as it is:
the dependency files (`pip_requirements.managerFilePatterns`, `enabledManagers`), the image annotations (`# renovate:` lines and the
two `customManagers`), and the package rules for what must not be grouped. Copy: `renovate.json`; in `.gitlab-ci.yml` the stage
`maintenance`, `RENOVATE_IMAGE`, the jobs `renovate`, `renovate:alert`, `renovate:validate` and the first rule of `.not-nightly`
(the three `YTP_*` variables are named per project); the `workflow:` rule for `renovate/` branches; `scripts/ops/nightly_alert.py`
(`--title`, `--what`, `--always`); the three tests (`test_renovate_config.py` and the Renovate part of `test_pipeline.py`).

### The app (C3)

`app/` is a FastAPI package (`ytp`) with its own Dockerfile. Its **unit tests** live in
`tests/unit/test_app_*.py` like all others and run in the normal `test:unit` job, which also
installs `requirements-app.txt` (the app's pinned dependencies plus the test client). CI has
no Docker daemon, so the **image build** cannot be checked there: `tests/unit/test_app_image.py`
pins what the build and compose rely on (pinned base, health check, non-root, no published
port), and `tests/system/test_c3_app_image.py` builds the real image, runs it as an arbitrary
uid and waits for Docker's health status (gated like the other host tests; on the VM:
`make test-system`, or by hand `docker compose build app && docker compose up -d app &&
docker compose ps`, where the app must show `healthy`).

### Tests that need real credentials (C1)

`tests/system/test_c1_qbittorrent_login.py` starts a real qBittorrent with a seeded login
(needs Docker and the image, no VPN). `tests/system/test_c1_tunnel.py` starts the real
stack and checks that gluetun is healthy and qBittorrent leaves through the tunnel; it
needs ExpressVPN credentials and runs only with `YTP_VPN_ENV_FILE=/path/to/.env`, e.g.
on the media VM: `YTP_VPN_ENV_FILE=.env make test-system`. Without that variable it
skips, even under `REQUIRE_CAPABILITIES`. It uses a throwaway project name and data
folder; it does not touch the running stack or the media volume.

## UI tests: one technology (#106)

Every UI check is a Robot case. The owner's rule: automate everything, no manual run before a merge.

**Why SeleniumLibrary and not the Robot `Browser` library (Playwright).** The suite already ran 67 cases
on SeleniumLibrary in CI; `Browser` would mean a second stack (Node, `rfbrowser init`, browsers downloaded
at job time) and rewriting those cases. What the Playwright checks needed beyond SeleniumLibrary is small
and is covered by plain keywords: a cookie's HttpOnly/SameSite (`Cookie Details`), what the page asked the
app for (browser resource timing), the browser console (`Browser Console Errors`), geometry and computed
style (`Execute Javascript`), and "another device" for sessions and cross-site requests (a plain HTTP client
with its own cookie jar, not a second browser). They live in `tests/ui/lib/ytpbrowser.py`. What
Playwright did with routes becomes browser DevTools commands, which work on a local Chrome and on the remote
Selenium of the CI job: a script that must not load is `Block Requests` (`Network.setBlockedURLs`); an
answer that is staged or held back is `Stage Answer` (a `fetch` wrapper injected with
`Page.addScriptToEvaluateOnNewDocument`; `Release Held Answers` lets a held one through; `body_has` narrows a rule to requests whose sent text contains it, so the first and the second submit of one request are answered differently, and `Staged Requests Seen` reads back what the page really sent: `17_download_again`, #138).

**The browser console in every case.** Each case ends with `The Browser Console Is Clean`: it fails when the
browser logged an error-level line while the case ran (an uncaught script error, a failed request, a refused
`/static/` file, a CSP violation). That is the old aggregate check, now per case, so the failing case is the
one that did it. Expected lines are listed by name: the 401 of `/api/auth/me` that a page opened before sign-in
gets (common to all cases), and what a suite provokes on purpose (`${CONSOLE_IGNORE}` in its Variables: a wrong
password, an invalid form, a failing download, the reload page). The reload page (`/reload-needed`) is the one page that is expected to log a console error: its own
400, which is its status on purpose (`12_page_resilience` names it); its style and icon are static files, so
the CSP has nothing to refuse and the browser does not ask for `/favicon.ico` (#115).

**The design guard (#129).** `tests/ui/robot/15_design.robot` opens every page, tab and open question or
window, on a computer and on a phone, and checks it against `docs/design.md` (`tests/ui/lib/design_audit.js`
with `tests/ui/lib/design_rules.json`): no framed areas, no button whose look is none of the variants, no
download row whose actions wrap. It also saves a picture of every screen in
`reports/robot/screenshots/`; the `test:ui` job keeps `reports/` as an artifact, so a reviewer looks at the UI
and not only at the results. The suite was proved red on the state before #129 (the cancel question of #128:
a 44 px Cancel/Yes/No of its own, a rounded frame, buttons stacked under Prio). Never weaken it, or the rules
file, to get green; see "Changing the rules" in `docs/design.md`.

**Phones.** A phone is a second browser (`Open A Phone`: touch, a narrow screen, a phone's user agent) with its
own session, opened for the case and closed afterwards. A phone browser widens its window to fit a page that
is too wide, so `window.innerWidth` alone never objects: the sideways-scroll check (`Page Should Not Scroll
Sideways`) takes the screen's width and compares the page's width with it, and the strict form also names the
elements that run past the edge unless a scroll container of their own reaches them.

**Mapping of the old checks.** The Playwright script `tests/system/browser/ui_checks.py` and its runner
`tests/system/test_c43_browser.py` were removed when the last check had a Robot case (#106). Every check
proved itself with a **mutation control** (break the feature in the app, the case must fail) before its old
check was deleted; the table is the record of where each went and what breaks it. "Moved" means the Robot case
exists and its mutation was run.

| # | Old check (`ui_checks.py`) | Robot case | Mutation that makes it fail |
|---|---|---|---|
| 1 | a visitor sees only the sign-in form and nothing is asked of the app | `11_auth_security`: A Visitor Sees Only The Sign In Form And Nothing Is Asked Of The App (moved) | the CSS rule that hides `[data-auth-only]` from a visitor is emptied |
| 2 | a wrong password is refused with a message and no cookie | `11_auth_security`: A Wrong Password Is Refused With A Message And No Cookie (moved) | a failed login also sets a session cookie |
| 3 | too many wrong passwords are braked | `11_auth_security`: Too Many Wrong Passwords Are Braked (moved) | the per-name limit is 500 instead of 5 |
| 4 | the admin signs in, cookie HttpOnly and SameSite=Strict | `11_auth_security`: The Admin Signs In And The Cookie Is HttpOnly And SameSite Strict (moved) | `httponly=False`; `samesite="lax"` |
| 5 | logout ends the session, a copied cookie is dead | `11_auth_security`: Logout Ends The Session On The Server So A Copied Cookie Is Dead (moved) | logout does not end the server session |
| 6 | scripts start and URLs are versioned | `11_auth_security`: Scripts Start And Their Addresses Are Versioned (moved) | the `?v=` is left out of the script addresses |
| 7 | the navigation reads in order | `03_navigation`: The Navigation Reads In Order (moved) | the Input entry loses `aria-current`; the Search label reads "Subscriptions" |
| 8 | the navigation groups expand and collapse (#107) | `03_navigation`: The Navigation Groups Expand And Collapse (moved) | the toggle only ever opens the group |
| 9 | a deep link expands its navigation group, the tab rows are gone (#107) | `03_navigation`: A Deep Link Expands Its Group (moved) | the Settings group is not opened by a deep link |
| 10 | a YouTube link becomes a job | `04_youtube_and_podcast`: A YouTube Link Becomes A Job (moved; the new job must exist for the account and be the one the result names) | the result line names no job |
| 11 | the dashboard tab opens the dashboard | `06_dashboard`: The Dashboard Entry Opens The Overview And The Jobs Tab Lists Downloads (moved) | the Dashboard group is not marked current; `#jobs` shows the overview |
| 12 | the VPN bar opens the VPN part from the dashboard | `08_vpn`: The Vpn Bar Opens The Vpn Part From The Dashboard (moved) | the VPN bar links to `#jobs` |
| 13 | the VPN bar works from the input page too | `08_vpn`: The Vpn Bar Works From The Input Page Too (moved) | the VPN bar links to `/settings#vpn` |
| 14 | subscriptions scrolls, the guide opens and closes | `03_navigation`: The Subscriptions Page Is For Managing And The How To Guide Closes With Escape (moved) | the guide ignores Esc; the Subscriptions entry is not marked current |
| 15 | the subscription settings window saves resolution and check interval | `13_settings`: The Subscription Settings Window Saves Resolution And Check Interval (moved; also reads the saved values back from the API) | Esc does not close the window; the page is not locked behind it; the row no longer says "paused". (The focus going back to the button is the browser's own job for a modal dialog: breaking the app's line for it changes nothing, so it has no mutation.) |
| 16 | the admin saves the server defaults | `13_settings`: The Admin Saves The Server Defaults On The Settings Page (moved) | `PATCH /api/settings/defaults` answers but does not store |
| 17 | the subscription settings window saves the check mode | `13_settings`: The Subscription Settings Window Saves The Check Mode (moved) | the summary text "smart, still learning" changes |
| 18 | the admin sets the smart check numbers | `13_settings`: The Admin Sets The Smart Check Numbers (moved) | the limit of `smart_before_minutes` is 600 instead of 60 |
| 19 | late resolution choices keep the admin panel's typed values | `13_settings`: Late Resolution Choices Keep The Admin Panels Typed Values (moved; the answer is held with `Stage Answer ... hold=True`) | the late answer re-renders the smart numbers |
| 20 | late resolution choices keep the settings window's typed values | `13_settings`: Late Resolution Choices Keep The Settings Windows Typed Values (moved) | the late answer refills the open window |
| 21 | on a phone the navigation is touchable and the page does not scroll sideways | `14_layout`: On A Phone The Navigation Is Touchable And The Page Does Not Scroll Sideways (moved; a second browser, `Open A Phone`; the width counts, see below) | the menu button is 36 px high (and its global minimum off); the navigation entries are 30 px; the page is 600 px wide |
| 22 | without its scripts the form warns and ends on the reload page | `12_page_resilience`: Without Its Scripts The Form Warns And Ends On The Reload Page (moved; `Block Requests` on `app.js`) | `/reload-needed` has no route; its page does not say "reload" |
| 23 | a new server version makes the open page offer a reload | `12_page_resilience`: A New Server Version Makes The Open Page Offer A Reload; The Banner Stays Away While The Version Is The Same (moved; the answer is staged) | the banner is never shown; the banner is shown whatever the version |
| 24 | a failed YouTube lookup says why, channel and title can be typed | `04_youtube_and_podcast`: A Failed YouTube Lookup Says Why And Channel And Title Can Be Typed (moved; the 502 is staged) | the bot-check explanation is gone; the hint "You can enter channel and title yourself" is empty |
| 25 | the admin makes an account on the settings page | `07_accounts`: The Admin Makes An Account On The Settings Page (moved) | the text "Account created" changes; the Settings group is not marked current |
| 26 | a user sees other tabs than the admin and none of the admin's jobs | `11_auth_security`: A User Sees Other Tabs Than The Admin And None Of The Admins Jobs (moved) | a plain user may list the accounts (`GET /api/accounts` is not admin-only) |
| 27 | the navigation shows Search and sets `aria-current` | `03_navigation`: The Navigation Shows Search And The Page Sets Aria Current (moved) | the Search entry is not marked current |
| 28 | a search shows the hits escaped, the failing source warned | `10_search`: The Search Shows Three Hits And Warns About The Failing Source; A Hit On A Disallowed Host Has No Link (moved) | the link loses `noreferrer`; the status line can no longer take the focus |
| 29 | selected hits are downloaded together with a summary | `10_search`: The Selected Hits Are Downloaded Together (moved) | the floating "Download (n)" button opens the dialog with a section per kind (#140) |
| 30 | unnumbered Mediathek episodes are numbered in date order | `10_search`: Mediathek Episodes Without Numbers Are Numbered Before They Are Sent (moved) | the episode label reads "Episode"; the direct job label loses its `E01` part |
| 31 | a source with 120 hits loads all of them | `10_search`: Load All Gets Every Hit Of A Source And Select All Takes Them (moved) | the load row moves above the hits; the progress bar value is always 0 |
| 32 | the options panel works with the keyboard, sources in a row | `10_search`: The Options Panel Works With The Keyboard And Lays The Sources Out In A Row (moved) | the sources are a grid, one per line; the arrow does not turn |
| 33 | a hit row is one line, at most as tall as its Download button (#129; before: 1.3x its checkbox) | `10_search`: A Hit Row Is One Line At Most As Tall As Its Download Button (moved) | the row's minimum height is 40 px; a source is framed again, has rounded corners (#109), or loses its separator line |
| 34 | on a phone a hit row keeps 44 px targets, no sideways scroll | `10_search`: On A Phone A Hit Row Keeps 44px Targets And Does Not Scroll Sideways (moved) | the phone checkbox target is 30 px; the Download button is 30 px; a source group is 520 px wide |
| 35 | downloading a YouTube hit shows the job, a torrent hit makes a magnet | `10_search`: A YouTube Hit Can Be Downloaded; A Torrent Hit Can Be Downloaded (moved; the job named in the result line must exist with the right type) | the "queued" text names job #99999 |
| 36 | an account without admin rights can search and download | `10_search`: A User Without Admin Rights Can Search And Download (moved) | `POST /api/search` is admin-only |
| 37 | a user changes the own password, the other devices are signed out | `11_auth_security`: A User Changes The Own Password And The Other Devices Are Signed Out (moved) | a password change keeps the other sessions |
| 38 | a page on another site cannot act with the admin's cookie | `11_auth_security`: A Page On Another Site Cannot Act With The Admins Cookie (moved) | the cross-site (Origin) check is switched off |
| 39 | the storage bar draws its segments (CSP) | `14_layout`: The Storage Bar Draws Its Segments In A Real Browser (moved; the dashboard answer is staged; the CSP complaint is read from the console) | the segment width is written as an inline `style` attribute (blocked by the CSP) |
| 40 | separator lines only sit between sections | `14_layout`: Separator Lines Only Sit Between Sections (moved; staged dashboard with and without a running job) | the input form starts with a line; the summaries lose their line; the status rail loses its border |
| 41 | no script errors, failed requests or bad static answers | every case: its Test Teardown `The Browser Console Is Clean` fails the case on any error-level console line (script error, failed request, refused static file, CSP violation); stricter than c43, which checked one aggregate list for the main page | a script error after start; a stylesheet that is not there; an inline style the CSP refuses |

### Which layer owns which behaviour (#126)

The owner's rule (decision of 2026-11-16): both layers stay, and each owns a clear part.

- **Node/unit tests own the details.** `tests/unit/test_page_scripts.py`, the browser-side tests in
  `tests/unit/test_web_ui.py` and the Python unit tests cover every edge case, limit ("exactly at the
  limit", "one above"), error text and input variant. They are cheap, so be thorough here.
- **Robot owns the flows.** Each page flow (type, submit, tick, navigate, open a dialog, see a
  result) works end to end in a real browser in `tests/ui/robot/`: the happy path plus the most
  important error path. The design guard is part of Robot.
- **Overlap is allowed.** A node test is deleted only if it checks exactly what a Robot case checks
  and nothing more. The MR must prove the Robot case really covers it: break the production code the
  node test pinned, watch the Robot case fail (a **reverse mutation**), restore the code, and record
  the failing Robot case and the mutation in the MR description. When in doubt, keep the test.

## Rules

1. **Per feature, per issue.** An issue is done when its acceptance criteria are covered by tests: unit for logic and config shape, integration for every boundary it touches, system for its observable behaviour, smoke if it adds something that must be alive, and a regression test for every bug found while building it.
2. **Negative tests are mandatory for safety features.** Show the guard works *and* that removing it breaks things (example: tun works with `NET_ADMIN`, is denied without it).
3. **Regression tests are named `test_<issue>_<what>`** (e.g. `test_c0_qbittorrent_has_no_network_of_its_own`), say in the docstring which bug or decision they pin, and are never deleted. Changing one needs its own issue.
4. **Unit tests never touch the real system.** Shell scripts are tested through stub commands on `PATH` (`tests/helpers/shell.py`) and test hooks like `CHECK_ROOT`, `OS_RELEASE`, `FSTAB_FILE`, `--dry-run`.
5. **System tests clean up after themselves.** Every container/volume is named `ytp-test-*` (`tests/helpers/docker.unique_name`) and removed in a fixture; CI's `after_script` sweeps leftovers.
6. **No test depends on the shell environment.** Compose tests run with variables the stack uses stripped from the environment (`tests/helpers/compose_cli.clean_env`).
7. **Snapshots change deliberately.** `make snapshot` regenerates `tests/regression/snapshots/`; the diff is reviewed in the MR.

## Where the tests run

- **Lint, unit, UI and integration** need no Docker daemon and run on the shared docker-executor runner.
  The `test:ui` job uses a pinned Selenium Chrome as a GitLab service; it does not use the host Docker daemon.
- **Smoke, system and regression** need the real youtube-premium host (Docker daemon, `/dev/net/tun`). They carry the tag `ytp-host` and run only on a dedicated runner on that VM. They are deliberately **not** run on the shared runner: it would need `/var/run/docker.sock` mounted or privileged dind, which gives any job root on a host that also builds other projects.
- **The `ytp-host` runner does not exist yet** (the VM is not provisioned). Until it does, these three jobs are gated by the CI/CD variable `YTP_HOST_RUNNER`: unless it is `"1"` they are absent from the pipeline. They do not block merge requests and they do not report a pass they did not earn. Run them by hand on the VM with `make smoke-host` / `make test`.
- **To enable them:** register a runner on the VM with the tag `ytp-host` (docker executor with the host socket mounted, or shell executor; see the header of `.gitlab-ci.yml`), then set `YTP_HOST_RUNNER=1` under Settings > CI/CD > Variables. From then on a missing daemon or tun device fails the job (`REQUIRE_CAPABILITIES=1`).

## Running

```bash
make venv
make test-unit          # seconds, no Docker needed
make test               # everything this machine can do; the rest is skipped with reasons
make test-ui            # Robot + Selenium UI tests (needs requirements-ui.txt, chromium, chromedriver)
make smoke-host         # on the media VM: full host checks against the real .env
```

Images used by system tests can point at a mirror:
`TEST_IMAGE_BUSYBOX=registry.lan/busybox:1.37 TEST_IMAGE_PYTHON=registry.lan/python:3.12-alpine`.

## Planned additions as the app grows

- `app/` code gets unit tests with coverage reported in `test:unit` (`--cov=app`).
- Contract tests for the qBittorrent and Jellyfin API wrappers against recorded responses (integration).
- Killswitch tests (#4, #21) live in `tests/system/` with `security` and run against a real gluetun.
- UI tests for the HTMX views (#24 to #29) in `tests/system/` with a headless browser.
