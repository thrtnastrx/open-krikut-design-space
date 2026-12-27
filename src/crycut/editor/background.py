"""Offline foreground masks from a separate native macOS process."""

import hashlib
import io
import json
import os
import platform
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from PIL import Image

from ..models import JsonObject
from .artwork import data_url, open_raster, parse_data_url

_SOURCE = Path(__file__).resolve().parent.parent / "macos_background_helper.m"
_LOCK = threading.Lock()
MANUAL = "Use the manual tools to remove the background."


def unavailable_reason() -> str | None:
    """Explain why automatic removal is unavailable on this computer."""
    if sys.platform != "darwin":
        return (
            "Automatic background removal is available on macOS 14 or later. " + MANUAL
        )
    version = platform.mac_ver()[0]
    try:
        major = int(version.split(".")[0])
    except ValueError:
        major = 0
    if major < 14:
        return "Automatic background removal requires macOS 14 or later. " + MANUAL
    return None


def _helper() -> Path:
    bundled = os.environ.get("CRYCUT_BUNDLED_HELPERS")
    if bundled and (Path(bundled) / "crycut-background").is_file():
        return Path(bundled) / "crycut-background"
    digest = hashlib.sha256(_SOURCE.read_bytes()).hexdigest()
    cache = Path.home() / "Library" / "Caches" / "crycut"
    target = cache / f"background-helper-{digest}"
    if target.is_file():
        return target
    cache.mkdir(parents=True, exist_ok=True)
    tools = subprocess.run(
        ["/usr/bin/xcode-select", "-p"], capture_output=True, timeout=10, check=False
    )
    if tools.returncode:
        raise ValueError(
            "Automatic background removal requires Apple Command Line Tools. " + MANUAL
        )
    with tempfile.TemporaryDirectory(prefix="build-", dir=cache) as directory:
        output = Path(directory) / "background-helper"
        result = subprocess.run(
            [
                "/usr/bin/xcrun",
                "clang",
                "-fobjc-arc",
                "-O2",
                "-mmacosx-version-min=14.0",
                str(_SOURCE),
                "-framework",
                "Foundation",
                "-framework",
                "CoreGraphics",
                "-framework",
                "CoreVideo",
                "-framework",
                "ImageIO",
                "-framework",
                "Vision",
                "-o",
                str(output),
            ],
            capture_output=True,
            timeout=120,
            check=False,
        )
        if result.returncode:
            raise ValueError("Could not build the background removal helper. " + MANUAL)
        os.replace(output, target)
    return target


def _mask_url(mask: Image.Image) -> str:
    output = io.BytesIO()
    # White RGB with the mask in alpha lets the browser use destination-in.
    rgba = Image.new("RGBA", mask.size, (255, 255, 255, 255))
    rgba.putalpha(mask)
    rgba.save(output, format="PNG")
    return data_url("image/png", output.getvalue())


def remove_background(value: Any) -> JsonObject:
    """Return masks for all foreground subjects and, if available, each subject."""
    reason = unavailable_reason()
    if reason:
        raise ValueError(reason)
    mime, data = parse_data_url(value, 60 * 1024 * 1024)
    if mime == "image/svg+xml":
        raise ValueError("Automatic background removal requires a raster image.")
    image = open_raster(data)
    image.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
    with _LOCK, tempfile.TemporaryDirectory(prefix="crycut-background-") as directory:
        root = Path(directory)
        source = root / "input.png"
        image.save(source, format="PNG")
        try:
            result = subprocess.run(
                [str(_helper()), str(source), str(root)],
                capture_output=True,
                timeout=120,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise ValueError(
                "Automatic background removal timed out. " + MANUAL
            ) from error
        if result.returncode:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            if result.returncode < 0 or not detail:
                detail = "The background removal helper stopped unexpectedly."
            raise ValueError(f"{detail[:500]} {MANUAL}")
        try:
            info = json.loads(result.stdout)
            count = int(info["count"])
            detected = int(info["detected"])
            width, height = int(info["width"]), int(info["height"])
            if count == 0:
                raise LookupError
            if not 1 <= count <= 13 or width <= 0 or height <= 0:
                raise ValueError("Invalid mask dimensions")
            masks = []
            for index in range(count):
                raw = (root / f"mask-{index}.raw").read_bytes()
                mask = Image.frombytes("L", (width, height), raw)
                if mask.size != image.size:
                    mask = mask.resize(image.size, Image.Resampling.LANCZOS)
                masks.append(_mask_url(mask))
        except LookupError as error:
            raise ValueError(
                "No subject was detected in this image. " + MANUAL
            ) from error
        except (KeyError, TypeError, ValueError, OSError) as error:
            raise ValueError(
                "The background removal helper returned an invalid mask. " + MANUAL
            ) from error
    return {"masks": masks, "detected": detected}
