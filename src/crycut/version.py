"""Application version and release history."""

import json
from pathlib import Path
from typing import Any

VERSION = "0.20.1"


def releases() -> list[dict[str, Any]]:
    """Return release notes, newest first."""
    data: list[dict[str, Any]] = json.loads(
        Path(__file__).with_name("releases.json").read_text(encoding="utf-8")
    )
    return data


def changelog() -> str:
    """Render the release history as Markdown."""
    lines = [
        "# Changelog",
        "",
        "Open Krikut Design Space follows [Semantic Versioning](https://semver.org/).",
        "Major versions contain incompatible changes, minor versions add features,",
        "and patch versions contain fixes. Each distinct change gets its own version.",
        "",
    ]
    for release in releases():
        lines.extend([f"## [{release['version']}] - {release['date']}", ""])
        for kind, entries in release["changes"].items():
            lines.extend([f"### {kind}", ""])
            lines.extend(f"- {entry}" for entry in entries)
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


if __name__ == "__main__":
    import sys

    target = Path(__file__).resolve().parents[2] / "CHANGELOG.md"
    target.write_text(changelog(), encoding="utf-8")
    sys.stdout.write(f"Wrote {target}\n")
