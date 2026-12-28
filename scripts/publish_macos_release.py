"""Build the Mac app and publish it as the GitHub Release for this version."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from crycut.version import VERSION  # noqa: E402

REPO = "thrtnastrx/open-krikut-design-space"
APP_NAME = "Open Krikut Design Space.app"
FORBIDDEN_NAMES = {
    "editor-data",
    "printer.json",
    "macos-draft.json",
    "photo-library",
}


def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
    """Run a command and raise if it fails."""
    return subprocess.run(command, check=True, text=True, **kwargs)  # type: ignore[arg-type]


def asset_name(version: str) -> str:
    """Return the release zip name for a version."""
    return f"Open-Krikut-Design-Space-{version}-mac.zip"


def scan_app(app: Path) -> None:
    """Reject a bundle that contains local user data."""
    for path in app.rglob("*"):
        if path.name in FORBIDDEN_NAMES or "editor-data" in path.parts:
            raise ValueError(f"Release app contains private data: {path}")
    settings = app / "Contents" / "Resources" / "settings.json"
    if settings.is_file():
        data = json.loads(settings.read_text(encoding="utf-8"))
        if data.get("project"):
            raise ValueError("Release app still points at a local project directory.")


def prepare_release_app(built: Path, destination: Path) -> None:
    """Copy the built app and remove the developer project path."""
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(built, destination, symlinks=True)
    settings = destination / "Contents" / "Resources" / "settings.json"
    settings.write_text("{}\n", encoding="utf-8")
    run(["/usr/bin/codesign", "--force", "--deep", "--sign", "-", str(destination)])
    run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(destination)])
    scan_app(destination)


def zip_app(app: Path, archive: Path) -> None:
    """Zip the .app bundle for a GitHub Release asset."""
    if archive.exists():
        archive.unlink()
    run(
        [
            "/usr/bin/ditto",
            "-c",
            "-k",
            "--keepParent",
            str(app),
            str(archive),
        ]
    )
    with zipfile.ZipFile(archive) as bundle:
        names = bundle.namelist()
    if not any(name.endswith(".app/Contents/Info.plist") for name in names):
        raise ValueError("Release zip does not contain the Mac app.")
    for name in names:
        parts = Path(name).parts
        if any(part in FORBIDDEN_NAMES for part in parts):
            raise ValueError(f"Release zip contains private data: {name}")


def publish(archive: Path, version: str) -> str:
    """Create or replace the GitHub Release for this version."""
    tag = f"v{version}"
    notes = f"Mac app for Open Krikut Design Space {version}."
    existing = subprocess.run(
        ["gh", "release", "view", tag, "--repo", REPO],
        capture_output=True,
        text=True,
    )
    if existing.returncode == 0:
        run(
            [
                "gh",
                "release",
                "upload",
                tag,
                str(archive),
                "--repo",
                REPO,
                "--clobber",
            ]
        )
    else:
        run(
            [
                "gh",
                "release",
                "create",
                tag,
                str(archive),
                "--repo",
                REPO,
                "--title",
                f"Open Krikut Design Space {version}",
                "--notes",
                notes,
                "--target",
                "main",
            ]
        )
    return f"https://github.com/{REPO}/releases/tag/{tag}"


def main() -> int:
    """Build, scan, and publish the current Mac app."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--skip-build",
        action="store_true",
        help="Reuse dist/Open Krikut Design Space.app instead of rebuilding",
    )
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.exit(1, "The Mac app release can only be built on macOS.\n")
    built = ROOT / "dist" / APP_NAME
    if not args.skip_build:
        run([sys.executable, str(ROOT / "scripts" / "build_macos_app.py")])
    if not built.is_dir():
        parser.exit(1, f"Mac app not found: {built}\n")

    archive = ROOT / "dist" / asset_name(VERSION)
    with tempfile.TemporaryDirectory(prefix="crycut-release-") as temporary:
        staged = Path(temporary) / APP_NAME
        prepare_release_app(built, staged)
        zip_app(staged, archive)
    url = publish(archive, VERSION)
    sys.stdout.write(f"{url}\n{archive.name}\n")
    return 0


if __name__ == "__main__":
    # gh uses the account already authenticated on this Mac.
    os.environ.setdefault("GH_CONFIG_DIR", str(Path.home() / ".config" / "gh"))
    raise SystemExit(main())
