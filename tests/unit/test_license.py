"""The AGPL-3.0-or-later license (issue #163): the unmodified text, the metadata, the README, and
docs/licenses.md naming every pinned dependency (so a new package cannot slip in unchecked)."""

from __future__ import annotations

import hashlib
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# gnu.org/licenses/agpl-3.0.txt, byte for byte
AGPL_SHA256 = "0d96a4ff68ad6d4b6f1f30f713b18d5184912ba8dd389f86aa7710db079abcb0"


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def test_license_is_the_unmodified_agpl_3_text():
    data = (ROOT / "LICENSE").read_bytes()
    assert hashlib.sha256(data).hexdigest() == AGPL_SHA256


def test_the_project_metadata_names_the_license():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["license"] == "AGPL-3.0-or-later"
    assert project["license-files"] == ["LICENSE"]


def test_the_readme_has_a_license_section_in_both_languages_and_links_the_text():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    section = readme.split("## License / Lizenz", 1)[1]
    assert "AGPL-3.0-or-later" in section
    assert "[LICENSE](LICENSE)" in section
    assert "docs/licenses.md" in section
    assert "freie Software" in section


def test_every_pinned_dependency_is_on_the_license_page():
    page = _norm((ROOT / "docs" / "licenses.md").read_text(encoding="utf-8"))
    pinned = set()
    for path in [*ROOT.glob("requirements-*.txt"), ROOT / "app" / "requirements.txt"]:
        for line in path.read_text(encoding="utf-8").splitlines():
            found = re.match(r"([A-Za-z0-9_.-]+)==", line.strip())
            if found:
                pinned.add(_norm(found[1]))
    assert pinned, "no pinned requirements found"
    missing = sorted(name for name in pinned if name not in page)
    assert not missing, f"docs/licenses.md does not name: {missing}"
