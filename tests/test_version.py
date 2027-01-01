import re
import tomllib
from pathlib import Path

from crycut import version
from test_editor import editor, request  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]


def test_versions_and_changelog_are_consistent():
    current = version.VERSION
    assert re.fullmatch(r"\d+\.\d+\.\d+", current)
    assert (
        tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
        == current
    )
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    assert (
        next(p for p in lock["package"] if p["name"] == "crycut")["version"] == current
    )
    history = version.releases()
    assert history[0]["version"] == current
    numbers = [tuple(map(int, r["version"].split("."))) for r in history]
    assert numbers == sorted(set(numbers), reverse=True)
    assert (ROOT / "CHANGELOG.md").read_text() == version.changelog()


def test_editor_serves_version(editor):  # noqa: F811
    status, page = request(editor, "/")
    assert status == 200
    assert (
        f"<title>Open Krikut Design Space v{version.VERSION}</title>".encode() in page
    )
    header = page.split(b'<header class="topbar">', 1)[1].split(b"</header>", 1)[0]
    brand = header.split(b'<div class="brand">', 1)[1].split(b"</div>", 1)[0]
    assert b'class="logo"' in brand
    assert b"Open Krikut Design Space" not in header
    assert version.VERSION.encode() not in header
    assert b"__APP_VERSION__" not in page
    assert request(editor, "/version.js")[0] == 200
    status, info = request(editor, "/api/version")
    assert status == 200
    assert info == {"version": version.VERSION, "releases": version.releases()}
