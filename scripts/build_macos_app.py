"""Build a standalone Open Krikut Design Space application inside the project directory."""

import argparse
import importlib.metadata
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from crycut.macos_bundle import compile_app, replace_app, run, sign  # noqa: E402

MACHO = {
    b"\xcf\xfa\xed\xfe",
    b"\xce\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
    b"\xbe\xba\xfe\xca",
}


def ignore(_directory: str, names: list[str]) -> set[str]:
    """Exclude caches and test suites from bundled runtime files."""
    return {
        name
        for name in names
        if name in ("__pycache__", "tests", "test") or name.endswith((".pyc", ".pyo"))
    }


def is_macho(path: Path) -> bool:
    """Return whether a file is a macOS executable or library."""
    if path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as stream:
        return stream.read(4) in MACHO


def dependencies(path: Path) -> list[str]:
    """List dynamic libraries referenced by a macOS binary."""
    output = run(["/usr/bin/otool", "-L", str(path)])
    return [
        line.strip().split(" (compatibility version", 1)[0]
        for line in output.splitlines()[1:]
        if line.strip()
    ]


def bundle_python(destination: Path) -> None:
    """Copy Python and the editor's installed runtime dependencies."""
    base = Path(sys.base_prefix).resolve()
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    (destination / "bin").mkdir(parents=True)
    (destination / "lib").mkdir()
    shutil.copy2(Path(sys.executable).resolve(), destination / "bin" / "python3")

    framework = base / "Python"
    if framework.is_file():
        shutil.copy2(framework, destination / "Python")
        # Homebrew's Python launcher starts the accompanying Python.app.
        python_app = base / "Resources" / "Python.app"
        if python_app.is_dir():
            shutil.copytree(python_app, destination / "Resources" / "Python.app")
    else:
        library = base / "lib" / f"lib{version}.dylib"
        if library.is_file():
            shutil.copy2(library, destination / "lib" / library.name)

    def ignore_stdlib(directory: str, names: list[str]) -> set[str]:
        excluded = ignore(directory, names)
        if Path(directory).resolve() == (base / "lib" / version).resolve():
            excluded.update(
                name
                for name in names
                if name
                in (
                    "site-packages",
                    "idlelib",
                    "tkinter",
                    "turtledemo",
                    "ensurepip",
                    "lib2to3",
                )
                or name.startswith("config-")
            )
        return excluded

    shutil.copytree(
        base / "lib" / version,
        destination / "lib" / version,
        ignore=ignore_stdlib,
    )
    site = destination / "lib" / version / "site-packages"
    site.mkdir()

    import tomllib

    with (ROOT / "pyproject.toml").open("rb") as stream:
        project = tomllib.load(stream)["project"]
    pending = list(project["dependencies"])
    installed: set[str] = set()
    while pending:
        requirement = pending.pop()
        match = re.match(r"[A-Za-z0-9_.-]+", requirement)
        if not match:
            continue
        name = re.sub(r"[-_.]+", "-", match.group(0)).lower()
        if name in installed:
            continue
        installed.add(name)
        distribution = importlib.metadata.distribution(name)
        for required in distribution.requires or []:
            if ";" in required:
                condition = required.split(";", 1)[1].strip()
                if "extra" in condition:
                    continue
                try:
                    from packaging.markers import Marker
                except ImportError:
                    name = re.match(r"[A-Za-z0-9_.-]+", required)
                    if name:
                        try:
                            importlib.metadata.distribution(name.group(0))
                        except importlib.metadata.PackageNotFoundError:
                            continue
                else:
                    if not Marker(condition).evaluate({"extra": ""}):
                        continue
            pending.append(required)
        for file in distribution.files or []:
            relative = Path(str(file))
            if relative.is_absolute() or ".." in relative.parts:
                continue
            if any(part in ("__pycache__", "tests") for part in relative.parts):
                continue
            if relative.suffix in (".pyc", ".pyo"):
                continue
            source = Path(str(distribution.locate_file(file)))
            if source.is_file():
                target = site / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)

    relocate(destination)


def relocate(python: Path) -> None:
    """Bundle external libraries and replace absolute library paths."""
    libraries = python / "lib" / "bundled"
    libraries.mkdir(parents=True, exist_ok=True)
    queue = [path for path in python.rglob("*") if is_macho(path)]
    copied: dict[Path, Path] = {}
    changed: set[Path] = set()

    while queue:
        binary = queue.pop()
        for dependency in dependencies(binary):
            if not dependency.startswith(("/opt/", "/usr/local/")):
                continue
            source = Path(dependency).resolve()
            if not source.is_file():
                raise ValueError(f"Missing library {dependency}, required by {binary}")
            if source.name == "Python" and (python / "Python").is_file():
                target = python / "Python"
            elif source in copied:
                target = copied[source]
            else:
                target = libraries / source.name
                if target.exists():
                    raise ValueError(f"Conflicting bundled library: {source.name}")
                shutil.copy2(source, target)
                copied[source] = target
                queue.append(target)
            binary.chmod(binary.stat().st_mode | 0o200)
            relative = os.path.relpath(target, binary.parent)
            run(
                [
                    "/usr/bin/install_name_tool",
                    "-change",
                    dependency,
                    "@loader_path/" + relative,
                    str(binary),
                ]
            )
            changed.add(binary)

    # Give bundled libraries relocatable identifiers.
    for library in copied.values():
        library.chmod(library.stat().st_mode | 0o200)
        run(
            [
                "/usr/bin/install_name_tool",
                "-id",
                "@loader_path/" + library.name,
                str(library),
            ]
        )
    if (python / "Python").is_file():
        framework = python / "Python"
        framework.chmod(framework.stat().st_mode | 0o200)
        run(
            ["/usr/bin/install_name_tool", "-id", "@loader_path/Python", str(framework)]
        )
        changed.add(framework)

    # Sign modified binaries and copied libraries before sealing the application.
    for binary in sorted(changed | set(copied.values())):
        binary.chmod(binary.stat().st_mode | 0o200)
        run(["/usr/bin/codesign", "--force", "--sign", "-", str(binary)])


def create_icon(resources: Path) -> None:
    """Draw the application's sticker icon."""
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((64, 64, 960, 960), radius=200, fill="#20343b")
    import math

    def star(outer: float, inner: float) -> list[tuple[float, float]]:
        points = []
        for index in range(10):
            angle = -math.pi / 2 + index * math.pi / 5
            radius = outer if index % 2 == 0 else inner
            points.append(
                (512 + radius * math.cos(angle), 530 + radius * math.sin(angle))
            )
        return points

    draw.polygon(star(350, 165), fill="#ffffff")
    draw.polygon(star(295, 135), fill="#8ce0c8")
    with tempfile.TemporaryDirectory() as directory:
        iconset = Path(directory) / "crycut.iconset"
        iconset.mkdir()
        for size in (16, 32, 128, 256, 512):
            image.resize((size, size), Image.Resampling.LANCZOS).save(
                iconset / f"icon_{size}x{size}.png"
            )
            image.resize((size * 2, size * 2), Image.Resampling.LANCZOS).save(
                iconset / f"icon_{size}x{size}@2x.png"
            )
        run(
            [
                "/usr/bin/iconutil",
                "-c",
                "icns",
                str(iconset),
                "-o",
                str(resources / "crycut.icns"),
            ]
        )


def build(destination: Path) -> None:
    """Build the complete application without installing it."""
    if sys.platform != "darwin":
        raise ValueError(
            "The Open Krikut Design Space Mac app can only be built on macOS."
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=".crycut-build-", dir=destination.parent
    ) as temporary:
        app = Path(temporary) / destination.name
        sys.stdout.write("Compiling the Mac app…\n")
        sys.stdout.flush()
        compile_app(app)
        contents = app / "Contents"
        resources = contents / "Resources"
        macos = contents / "MacOS"

        from crycut import macos_bluetooth
        from crycut.editor import background, macos_tools

        helpers = {
            "crycut-tools": macos_tools.helper(),
            "crycut-background": background._helper(),
            "crycut-bluetooth": macos_bluetooth._helper(),
        }
        for name, source in helpers.items():
            shutil.copy2(source, macos / name)
            run(["/usr/bin/codesign", "--force", "--sign", "-", str(macos / name)])

        editor = resources / "editor"
        shutil.copytree(
            ROOT / "src" / "crycut",
            editor / "src" / "crycut",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        config = editor / "config"
        config.mkdir(parents=True)
        shutil.copytree(ROOT / "config" / "profiles", config / "profiles")
        shutil.copy2(ROOT / "config" / "timing.json", config / "timing.json")
        shutil.copy2(
            ROOT / "src" / "crycut" / "macos_launcher.py", resources / "launcher.py"
        )
        shutil.copy2(ROOT / "LICENSE", resources / "LICENSE")
        (resources / "settings.json").write_text(
            json.dumps({"project": str(ROOT)}, indent=2), encoding="utf-8"
        )

        sys.stdout.write("Bundling Python and editor dependencies…\n")
        sys.stdout.flush()
        bundle_python(resources / "python")
        create_icon(resources)
        info_path = contents / "Info.plist"
        with info_path.open("rb") as stream:
            info = plistlib.load(stream)
        info["CFBundleIconFile"] = "crycut"
        with info_path.open("wb") as stream:
            plistlib.dump(info, stream)
        sign(app)
        run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)])
        replace_app(app, destination)
    sys.stdout.write(f"Built {destination}\n")


def main() -> int:
    """Parse build options."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "dist" / "Open Krikut Design Space.app",
        help="Application bundle to create (default: dist/Open Krikut Design Space.app)",
    )
    args = parser.parse_args()
    try:
        build(args.output.expanduser().resolve())
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Cannot build the Mac app: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
