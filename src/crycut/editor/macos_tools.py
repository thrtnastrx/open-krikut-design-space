"""Built-in macOS image, document, font, and text tools."""

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from PIL import Image

from ..models import JsonObject

_SOURCE = Path(__file__).resolve().parent.parent / "macos_tools.swift"
_BUILD_LOCK = threading.Lock()
STYLES = {"none", "mono", "noir", "sepia", "comic", "posterize", "sharpen", "invert"}
EXTRA_IMAGES = {".heic", ".heif", ".webp", ".tif", ".tiff"}


def available() -> bool:
    """Return whether built-in macOS tools can run here."""
    return sys.platform == "darwin"


def helper() -> Path:
    """Compile and cache the native tools helper."""
    if not available():
        raise ValueError("This feature requires macOS.")
    bundled = os.environ.get("CRYCUT_BUNDLED_HELPERS")
    if bundled and (Path(bundled) / "crycut-tools").is_file():
        return Path(bundled) / "crycut-tools"
    digest = hashlib.sha256(_SOURCE.read_bytes()).hexdigest()
    cache = Path.home() / "Library" / "Caches" / "crycut"
    target = cache / f"editor-tools-{digest}"
    with _BUILD_LOCK:
        if target.is_file():
            return target
        cache.mkdir(parents=True, exist_ok=True)
        tools = subprocess.run(
            ["/usr/bin/xcode-select", "-p"],
            capture_output=True,
            timeout=10,
            check=False,
        )
        if tools.returncode:
            raise ValueError("macOS editor tools require Apple Command Line Tools.")
        with tempfile.TemporaryDirectory(prefix="build-", dir=cache) as directory:
            output = Path(directory) / "editor-tools"
            try:
                result = subprocess.run(
                    [
                        "/usr/bin/xcrun",
                        "swiftc",
                        "-O",
                        "-parse-as-library",
                        "-target",
                        f"{os.uname().machine}-apple-macosx14.0",
                        str(_SOURCE),
                        "-o",
                        str(output),
                    ],
                    capture_output=True,
                    timeout=180,
                    check=False,
                )
            except subprocess.TimeoutExpired as error:
                raise ValueError(
                    "Building the macOS editor tools timed out."
                ) from error
            if result.returncode:
                detail = result.stderr.decode("utf-8", errors="replace").strip()
                raise ValueError(
                    f"Could not build the macOS editor tools. {detail[-1000:]}"
                )
            os.replace(output, target)
    return target


def run(command: str, **values: Any) -> JsonObject:
    """Run one native command in a separate process."""
    executable = helper()
    with tempfile.TemporaryDirectory(prefix="crycut-tools-request-") as directory:
        request = Path(directory) / "request.json"
        request.write_text(json.dumps({"command": command, **values}), encoding="utf-8")
        try:
            result = subprocess.run(
                [str(executable), str(request)],
                capture_output=True,
                timeout=120,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise ValueError("The macOS editor tool timed out.") from error
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(detail[:1000] or "The macOS editor tool stopped unexpectedly.")
    try:
        value = json.loads(result.stdout)
    except ValueError as error:
        raise ValueError("The macOS editor tool returned an invalid result.") from error
    if not isinstance(value, dict):
        raise ValueError("The macOS editor tool returned an invalid result.")
    return value


def convert(data: bytes, suffix: str, page: Any = None) -> bytes | JsonObject:
    """Convert a macOS-supported image or PDF page to PNG."""
    if not available():
        raise ValueError(
            "HEIC and PDF import require macOS. Import PNG, JPEG, or SVG on this computer."
        )
    with tempfile.TemporaryDirectory(prefix="crycut-import-") as directory:
        root = Path(directory)
        source, output = root / ("input" + suffix), root / "output.png"
        source.write_bytes(data)
        if suffix == ".pdf":
            if page is None:
                return run("pdf-info", input=str(source))
            if type(page) is not int or page < 0:
                raise ValueError("Invalid PDF page.")
            run("pdf", input=str(source), output=str(output), page=page)
        else:
            run("convert", input=str(source), output=str(output))
        return output.read_bytes()


def fonts() -> list[str]:
    """List installed font families."""
    if available():
        result = run("fonts").get("fonts", [])
        return [name for name in result if isinstance(name, str)]
    executable = shutil.which("fc-list")
    if executable:
        try:
            result = subprocess.run(
                [executable, ":", "family"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return []
        if result.returncode == 0:
            names = {
                name.strip()
                for line in result.stdout.splitlines()
                for name in line.split(",")
                if name.strip()
            }
            return sorted(names, key=str.casefold)
    return []


def image_request(value: Any, directory: Path) -> Path:
    """Decode an embedded raster image into a temporary PNG."""
    from .artwork import open_raster, parse_data_url

    mime, data = parse_data_url(value, 60 * 1024 * 1024)
    if mime == "image/svg+xml":
        raise ValueError("This tool requires a raster image.")
    image = open_raster(data)
    image.thumbnail((3000, 3000), Image.Resampling.LANCZOS)
    path = directory / "input.png"
    image.save(path, "PNG")
    return path


def png_asset(data: bytes) -> JsonObject:
    """Return a generated PNG as an editor asset."""
    from .artwork import data_url, open_raster

    image = open_raster(data)
    output = io.BytesIO()
    image.save(output, "PNG")
    return {
        "src": data_url("image/png", output.getvalue()),
        "width": image.width,
        "height": image.height,
        "kind": "png",
        "opaque": image.getchannel("A").getextrema()[0] == 255,
        "warnings": [],
    }


def effect_settings(value: Any) -> JsonObject:
    """Validate image effect settings."""
    from .artwork import number

    if not isinstance(value, dict):
        raise ValueError("Invalid image effects.")
    style = value.get("style", "none")
    if not isinstance(style, str) or style not in STYLES:
        raise ValueError("Unknown image effect.")
    return {
        "style": style,
        **{
            key: number(value.get(key, 0), key.capitalize(), -100, 100)
            for key in ("brightness", "contrast", "saturation")
        },
    }


def effects(body: JsonObject) -> JsonObject:
    """Apply Core Image effects to an image."""
    options = effect_settings(body.get("effects"))
    with tempfile.TemporaryDirectory(prefix="crycut-effects-") as directory:
        root = Path(directory)
        source = image_request(body.get("image"), root)
        output = root / "output.png"
        run("effects", input=str(source), output=str(output), **options)
        return png_asset(output.read_bytes())


def qr(body: JsonObject) -> JsonObject:
    """Generate a QR code with a white quiet zone."""
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Enter text or a link for the QR code.")
    if len(text.encode("utf-8")) > 1000:
        raise ValueError("QR code text must be 1000 bytes or less.")
    correction = body.get("correction", "M")
    if correction not in ("L", "M", "Q", "H"):
        raise ValueError("Invalid QR code error correction.")
    with tempfile.TemporaryDirectory(prefix="crycut-qr-") as directory:
        output = Path(directory) / "qr.png"
        run("qr", text=text, correction=correction, output=str(output))
        return png_asset(output.read_bytes())


def recognize(body: JsonObject) -> JsonObject:
    """Recognize text in an image with Apple Vision."""
    with tempfile.TemporaryDirectory(prefix="crycut-ocr-") as directory:
        source = image_request(body.get("image"), Path(directory))
        return run("ocr", input=str(source))
