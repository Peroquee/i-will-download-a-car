# Licenses (issue #163)

youtube-premium is licensed under the **GNU Affero General Public License, version 3 or any later
version** (AGPL-3.0-or-later). The text is [LICENSE](../LICENSE), unmodified; `pyproject.toml` says
the same in its metadata. Existing files carry no license header; a new file may start with
`SPDX-License-Identifier: AGPL-3.0-or-later`.

This page is what the dependencies are licensed under, checked on 2026-12-11 from the metadata of
the pinned versions (`app/requirements.txt` and the `requirements-*.txt` files). The rule: MIT, BSD,
Apache-2.0, ISC, MPL-2.0, PSF, Unlicense, LGPL and GPL-3 are compatible with AGPL-3.0; a GPL-2.0-only
package would not be. **There is none.** Nothing is bundled into this repository's code: the
packages are installed by pip, the programs run as separate processes or containers.

## What runs in the app image (`app/Dockerfile`)

| Package | License |
|---|---|
| fastapi, starlette (BSD-3-Clause), uvicorn (BSD-3-Clause), pydantic, pydantic_core, annotated-doc, annotated-types, anyio, h11, idna, click, typing_extensions, typing-inspection, packaging | MIT, BSD-3-Clause, Apache-2.0 OR BSD-2-Clause, PSF-2.0 |
| APScheduler, tzlocal, opentelemetry-api | MIT, MIT, Apache-2.0 |
| httpx2 (+ httpcore2) | BSD-3-Clause |
| yt-dlp | Unlicense (public domain), used as a Python library |
| ffmpeg (Debian package, `apt-get install ffmpeg`) | LGPL-2.1+ / GPL-2+ / GPL-3 by build option; only started as a separate program by yt-dlp, never linked |
| python:3.12-slim-bookworm | PSF license, Debian packages with their own licenses |

## What runs next to it (`docker-compose.yml`, pulled by tag, not part of this repository)

| Image | License | How it is used |
|---|---|---|
| qBittorrent (linuxserver.io) | GPL-2.0-or-later | its own container, talked to over its web API |
| gluetun | MIT | its own container (the VPN) |
| Caddy | Apache-2.0 | its own container (the proxy) |
| ntfy | Apache-2.0 / GPL-2.0 (dual) | its own container, HTTP only |
| Jellyfin | GPL-2.0 | not in this stack; the app calls its HTTP API |

Separate programs that talk over a socket, a pipe or HTTP do not make this project a derivative
work of them; the AGPL does not extend to them and theirs does not extend to this project.

## Test and build tools (development only, never in the images)

| Package | License |
|---|---|
| pytest, pytest-timeout, pytest-xdist (+ execnet), pluggy, iniconfig, PyYAML | MIT |
| robotframework, robotframework-seleniumlibrary, selenium, robotframework-pythonlibcore | Apache-2.0 |
| trio, trio-websocket, outcome, sniffio, wsproto, websocket-client, urllib3, requests, certifi | MIT / Apache-2.0 / BSD; certifi MPL-2.0 |
| PySocks, sortedcontainers, attrs, defusedxml, filelock, platformdirs | BSD, Apache-2.0, MIT, PSF |
| ruff | MIT |
| yamllint | GPL-3.0-or-later (run as a program in CI; not imported by any code of this project) |
| shellcheck-py (wraps the ShellCheck binary) | the wrapper is MIT; ShellCheck itself is GPL-3.0 (run as a program in CI) |
| pip-audit and its dependencies (cyclonedx-python-lib, CacheControl, license-expression, boolean.py, packageurl-python, py-serializable, rich, markdown-it-py, mdurl, Pygments, pyparsing, pathspec, msgpack, tomli, tomli_w, truststore, pip_api, pip-requirements-parser) | Apache-2.0, MIT, BSD; pathspec MPL-2.0 |

There is no `package.json`: the UI tests are Robot Framework with Selenium (Python), and the page's
JavaScript is plain files in `app/ytp/static/` with no npm dependency.

## Not code, and not covered by the AGPL

* `app/ytp/static/tmdb-logo.svg` is TMDb's logo, shown with the notice TMDb requires next to the
  posters it provides (#145); it stays under TMDb's terms of use for its brand assets, not under
  this license.
* `tests/fixtures/search/` holds recorded answers of the Internet Archive, Wikimedia Commons and
  similar APIs (metadata of public items such as Big Buck Bunny). They are test data, not code; the
  facts and titles in them belong to their sources.
