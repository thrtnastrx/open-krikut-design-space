"""Record a distinct change and update all application version references."""

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def replace(path: Path, pattern: str, replacement: str) -> None:
    """Replace one required version reference."""
    text = path.read_text(encoding="utf-8")
    updated, count = re.subn(pattern, replacement, text, count=1, flags=re.MULTILINE)
    if count != 1:
        raise ValueError(f"Version reference not found in {path}")
    path.write_text(updated, encoding="utf-8")


def main() -> int:
    """Bump the semantic version and add a changelog entry."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part", choices=["major", "minor", "patch"])
    parser.add_argument("message", help="Description of the change")
    parser.add_argument(
        "--kind",
        choices=["Added", "Changed", "Fixed", "Removed", "Deprecated", "Security"],
        default=None,
    )
    args = parser.parse_args()
    from crycut import version

    # Read the source directly; cached bytecode can retain a previous version
    # when two bumps happen within the same second.
    source = (ROOT / "src/crycut/version.py").read_text(encoding="utf-8")
    match = re.search(r'^VERSION = "(\d+)\.(\d+)\.(\d+)"$', source, re.MULTILINE)
    if match is None:
        raise ValueError("Could not read the current version.")
    major, minor, patch = (int(part) for part in match.groups())
    if args.part == "major":
        major, minor, patch = major + 1, 0, 0
    elif args.part == "minor":
        minor, patch = minor + 1, 0
    else:
        patch += 1
    new = f"{major}.{minor}.{patch}"
    kind = args.kind or ("Fixed" if args.part == "patch" else "Added")
    history_path = ROOT / "src/crycut/releases.json"
    history = json.loads(history_path.read_text(encoding="utf-8"))
    history.insert(
        0,
        {
            "version": new,
            "date": date.today().isoformat(),
            "changes": {kind: [args.message]},
        },
    )
    history_path.write_text(
        json.dumps(history, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    replace(ROOT / "src/crycut/version.py", r'^VERSION = ".*"$', f'VERSION = "{new}"')
    replace(ROOT / "pyproject.toml", r'^version = ".*"$', f'version = "{new}"')
    replace(
        ROOT / "uv.lock",
        r'(\[\[package\]\]\nname = "crycut"\nversion = ")[^"]+(")',
        rf"\g<1>{new}\g<2>",
    )
    (ROOT / "CHANGELOG.md").write_text(version.changelog(), encoding="utf-8")
    sys.stdout.write(f"{new}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
