"""Build the macOS editor application and its browser companion."""

import hashlib
import json
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from .models import JsonObject
from .version import VERSION

SOURCE = Path(__file__).with_name("macos_app.swift")
_LOCK = threading.Lock()
_NATIVE_LOCK = threading.Lock()


def run(command: list[str], timeout: int = 300) -> str:
    """Run a build command and report its error output."""
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError(f"Could not run {command[0]}: {error}") from error
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise ValueError(f"{Path(command[0]).name} failed: {detail[-2000:]}")
    return result.stdout


def compile_app(app: Path) -> None:
    """Create and compile a macOS application bundle."""
    if sys.platform != "darwin":
        raise ValueError(
            "The Open Krikut Design Space Mac app can only be built on macOS."
        )
    contents = app / "Contents"
    (contents / "MacOS").mkdir(parents=True, exist_ok=True)
    (contents / "Resources").mkdir(parents=True, exist_ok=True)
    info: dict[str, Any] = {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleDisplayName": "Open Krikut Design Space",
        "CFBundleExecutable": "crycut",
        "CFBundleIdentifier": "org.crycut.editor",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": "Open Krikut Design Space",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "CrycutSourceDigest": hashlib.sha256(SOURCE.read_bytes()).hexdigest(),
        "LSMinimumSystemVersion": "14.0",
        "LSApplicationCategoryType": "public.app-category.graphics-design",
        "NSHighResolutionCapable": True,
        "NSPrincipalClass": "NSApplication",
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
        "NSBluetoothAlwaysUsageDescription": (
            "Open Krikut Design Space uses Bluetooth to connect to your StickerPix printer."
        ),
        "NSBluetoothPeripheralUsageDescription": (
            "Open Krikut Design Space uses Bluetooth to connect to your StickerPix printer."
        ),
    }
    with (contents / "Info.plist").open("wb") as stream:
        plistlib.dump(info, stream)
    (contents / "Resources" / "en.lproj").mkdir(exist_ok=True)
    run(
        [
            "/usr/bin/xcrun",
            "swiftc",
            "-O",
            "-swift-version",
            "5",
            "-parse-as-library",
            "-target",
            f"{platform.machine()}-apple-macosx14.0",
            str(SOURCE),
            "-o",
            str(contents / "MacOS" / "crycut"),
        ]
    )


def sign(app: Path) -> None:
    """Sign the local application for use on this Mac."""
    run(["/usr/bin/codesign", "--force", "--sign", "-", str(app)])


def companion() -> Path:
    """Find or build the native application used by the browser editor."""
    bundled = os.environ.get("CRYCUT_BUNDLED_HELPERS")
    if bundled:
        executable = Path(bundled) / "crycut"
        if executable.is_file():
            return executable
    digest = hashlib.sha256(SOURCE.read_bytes()).hexdigest()
    from .paths import ROOT

    local = ROOT / "dist" / "Open Krikut Design Space.app"
    try:
        with (local / "Contents" / "Info.plist").open("rb") as stream:
            info = plistlib.load(stream)
        local_executable = local / "Contents" / "MacOS" / "crycut"
        if (
            info.get("CFBundleIdentifier") == "org.crycut.editor"
            and info.get("CrycutSourceDigest") == digest
            and local_executable.is_file()
        ):
            return local_executable
    except (OSError, plistlib.InvalidFileException):
        pass

    cache = Path.home() / "Library" / "Caches" / "crycut"
    directory = cache / f"mac-app-{digest}"
    app = directory / "Open Krikut Design Space.app"
    executable = app / "Contents" / "MacOS" / "crycut"
    with _LOCK:
        if executable.is_file():
            return executable
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="build-app-", dir=cache) as temporary:
            built = Path(temporary) / "Open Krikut Design Space.app"
            compile_app(built)
            sign(built)
            directory.mkdir(parents=True, exist_ok=True)
            os.replace(built, app)
    return executable


def native_request(body: JsonObject) -> JsonObject:
    """Open a native import window for the browser editor."""
    if sys.platform != "darwin":
        raise ValueError("This feature requires macOS.")
    action = body.get("action")
    if action not in ("photos", "playground", "continuity"):
        raise ValueError("Unknown macOS action.")
    request: JsonObject = {"action": action}
    if action == "playground":
        prompt = body.get("prompt", "")
        if not isinstance(prompt, str) or len(prompt) > 500:
            raise ValueError("Enter an image description of up to 500 characters.")
        request["prompt"] = prompt
        if body.get("image") is not None:
            from .editor.artwork import open_raster, parse_data_url

            mime, data = parse_data_url(body["image"], 60 * 1024 * 1024)
            if mime != "image/png":
                raise ValueError("The starting image must be a PNG.")
            open_raster(data)
            request["image"] = body["image"]
    if not _NATIVE_LOCK.acquire(blocking=False):
        raise ValueError("Finish or cancel the open macOS window first.")
    try:
        executable = companion()
        with tempfile.TemporaryDirectory(prefix="crycut-native-") as directory:
            root = Path(directory)
            source = root / "request.json"
            source.write_text(json.dumps(request), encoding="utf-8")
            try:
                result = subprocess.run(
                    [str(executable), "--native-request", str(source)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    timeout=1800,
                    check=False,
                )
            except subprocess.TimeoutExpired as error:
                raise ValueError("The macOS import window timed out.") from error
            output = root / "result.json"
            if not output.is_file():
                detail = result.stderr.decode("utf-8", errors="replace").strip()
                raise ValueError(
                    "The macOS import window closed unexpectedly."
                    + (f" {detail[-500:]}" if detail else "")
                )
            value = json.loads(output.read_text(encoding="utf-8"))
            if not isinstance(value, dict):
                raise ValueError("The macOS import window returned an invalid result.")
            return value
    finally:
        _NATIVE_LOCK.release()


def replace_app(built: Path, destination: Path) -> None:
    """Replace a previously built application after a successful build."""
    backup = destination.with_name(destination.name + ".previous")
    if destination.exists():
        info = destination / "Contents" / "Info.plist"
        try:
            with info.open("rb") as stream:
                identifier = plistlib.load(stream).get("CFBundleIdentifier")
        except (OSError, plistlib.InvalidFileException) as error:
            raise ValueError(
                f"Cannot replace {destination}: it is not an Open Krikut Design Space app."
            ) from error
        if identifier != "org.crycut.editor":
            raise ValueError(
                f"Cannot replace {destination}: it is not an Open Krikut Design Space app."
            )
        if backup.exists():
            raise ValueError(f"A previous build remains at {backup}.")
        destination.rename(backup)
    try:
        built.rename(destination)
    except OSError:
        if backup.exists():
            backup.rename(destination)
        raise
    if backup.exists():
        shutil.rmtree(backup)
