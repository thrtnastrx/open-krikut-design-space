"""Build the offline template library from downloaded, licensed source collections."""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import io
import json
import math
import re
import subprocess
import sys
import tempfile
import textwrap
import xml.etree.ElementTree as ET
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from crycut.editor import artwork, macos_tools  # noqa: E402

Obj = dict[str, Any]
OUT = ROOT / "src" / "crycut" / "editor" / "template_data"
CC0 = "https://creativecommons.org/publicdomain/zero/1.0/"
MIT = "https://opensource.org/license/mit"
SVG = artwork.SVG

collections: dict[str, Obj] = {}
templates: list[Obj] = []
assets: dict[str, Obj] = {}
SRC = Path()


def slug(value: str) -> str:
    """Return a stable identifier."""
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def shape(
    kind: str, x: float, y: float, w: float, h: float, fill: str, **extra: Any
) -> Obj:
    """Create a shape."""
    return {"type": kind, "x": x, "y": y, "w": w, "h": h, "fill": fill, **extra}


def rect(x: float, y: float, w: float, h: float, fill: str, **extra: Any) -> Obj:
    """Create a rectangle."""
    return shape("rect", x, y, w, h, fill, **extra)


def text(
    name: str,
    value: str,
    x: float,
    y: float,
    w: float,
    h: float,
    fill: str = "#20343b",
    bold: bool = True,
    **extra: Any,
) -> Obj:
    """Create editable text with a fitting box."""
    value = value.strip() or "Text"
    return {
        "type": "text",
        "name": name,
        "text": value[:500],
        "x": x,
        "y": y,
        "w": max(0.5, w),
        "h": max(0.5, h),
        "fill": fill,
        "font": extra.pop("font", "Arial"),
        "align": extra.pop("align", "center"),
        "bold": bold,
        "templateRole": "text",
        **extra,
    }


def wrap(value: str, width: int = 38) -> str:
    """Wrap long text into readable lines."""
    return "\n".join(
        textwrap.fill(line, width=width, break_long_words=False, break_on_hyphens=False)
        for line in value.split("\n")
    )


def add(
    collection: str,
    identifier: str,
    name: str,
    category: str,
    objects: list[Obj],
    tags: str = "",
    source: str = "",
) -> None:
    """Add a template and fit it inside the default printable sheet."""
    left = right = top = bottom = 0.0
    xs: list[float] = []
    ys: list[float] = []
    for o in objects:
        a = math.radians(o.get("rotation", 0))
        w = abs(o["w"] * math.cos(a)) + abs(o["h"] * math.sin(a))
        h = abs(o["w"] * math.sin(a)) + abs(o["h"] * math.cos(a))
        xs.extend([o["x"] - w / 2, o["x"] + w / 2])
        ys.extend([o["y"] - h / 2, o["y"] + h / 2])
    left, right, top, bottom = min(xs), max(xs), min(ys), max(ys)
    scale = min(1.0, 84 / (right - left), 156 / (bottom - top))
    cx, cy = (left + right) / 2, (top + bottom) / 2
    for o in objects:
        o["x"] = round((o["x"] - cx) * scale, 3)
        o["y"] = round((o["y"] - cy) * scale, 3)
        o["w"] = max(0.5, round(o["w"] * scale, 3))
        o["h"] = max(0.5, round(o["h"] * scale, 3))
        for key in ("radius", "strokeWidth"):
            if key in o:
                o[key] = round(o[key] * scale, 3)
    tid = f"{collection}-{slug(identifier)}"
    if any(t["id"] == tid for t in templates):
        raise ValueError(f"Duplicate template: {tid}")
    templates.append(
        {
            "id": tid,
            "name": name.strip()[:80],
            "category": category,
            "collection": collection,
            "tags": tags,
            "source": source or collections[collection]["url"],
            "objects": objects,
        }
    )


def render(svg: bytes, size: int = 400) -> Image.Image:
    """Render an SVG to inspect its visible bounds and colors."""
    _, w, h, _ = artwork.sanitize_svg(svg)
    k = size / max(w, h)
    ww, hh = max(1, round(w * k)), max(1, round(h * k))
    result = subprocess.run(
        ["rsvg-convert", "-w", str(ww), "-h", str(hh)],
        input=svg,
        capture_output=True,
        check=True,
    )
    return Image.open(io.BytesIO(result.stdout)).convert("RGBA")


def store_svg(
    identifier: str,
    data: bytes,
    collection: str,
    title: str,
    crop: bool = False,
    creator: str = "",
    url: str = "",
) -> str:
    """Sanitize and store vector artwork with its attribution."""
    if identifier in assets:
        return identifier
    clean, w, h, _ = artwork.sanitize_svg(data)
    root = ET.fromstring(clean)
    if crop:
        image = render(clean, 800)
        bounds = image.getchannel("A").point(lambda v: 255 if v > 8 else 0).getbbox()
        if not bounds:
            raise ValueError(f"Empty artwork: {identifier}")
        vx, vy, vw, vh = [
            float(v) for v in re.split(r"[\s,]+", root.get("viewBox", "").strip())
        ]
        x0, y0, x1, y1 = bounds
        pad = 2
        x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
        x1, y1 = min(image.width, x1 + pad), min(image.height, y1 + pad)
        # Preserve the rendered aspect ratio when the source stretches its viewBox.
        if abs((w / h) / (vw / vh) - 1) < 0.03:
            nx = vx + vw * x0 / image.width
            ny = vy + vh * y0 / image.height
            nw = vw * (x1 - x0) / image.width
            nh = vh * (y1 - y0) / image.height
            root.set("viewBox", f"{nx:.3f} {ny:.3f} {nw:.3f} {nh:.3f}")
            w, h = nw, nh
            root.set("width", f"{w:.3f}")
            root.set("height", f"{h:.3f}")
    clean, w, h, _ = artwork.sanitize_svg(ET.tostring(root, encoding="utf-8"))
    c = collections[collection]
    assets[identifier] = {
        "svg": clean.decode("utf-8"),
        "width": round(w, 3),
        "height": round(h, 3),
        "attribution": {
            "source": c["name"],
            "title": title,
            "creator": creator or c["creator"],
            "license": c["license"],
            "licenseUrl": c["licenseUrl"],
            "url": url or c["url"],
        },
    }
    return identifier


def picture(
    asset: str,
    x: float,
    y: float,
    w: float,
    h: float,
    name: str = "Artwork",
    stretch: bool = False,
) -> Obj:
    """Place artwork inside a box."""
    a = assets[asset]
    if not stretch:
        k = min(w / a["width"], h / a["height"])
        w, h = a["width"] * k, a["height"] * k
    return {
        "type": "image",
        "name": name,
        "asset": asset,
        "x": x,
        "y": y,
        "w": max(0.5, w),
        "h": max(0.5, h),
        "fill": "#000000",
    }


def ink_for(
    asset: str, fx: float = 0.5, fy: float = 0.5, fw: float = 0.5, fh: float = 0.3
) -> str:
    """Choose dark or light text for the center of an artwork."""
    a = assets[asset]
    image = render(a["svg"].encode(), 200)
    box = (
        max(0, int((fx - fw / 2) * image.width)),
        max(0, int((fy - fh / 2) * image.height)),
        min(image.width, max(1, int((fx + fw / 2) * image.width))),
        min(image.height, max(1, int((fy + fh / 2) * image.height))),
    )
    region = image.crop(box)
    bg = Image.new("RGBA", region.size, "white")
    bg.alpha_composite(region)
    raw = bg.convert("RGB").resize((20, 20)).tobytes()
    pixels = [tuple(raw[i : i + 3]) for i in range(0, len(raw), 3)]
    values = []
    for rgb in pixels:
        channels = []
        for v in rgb:
            s = v / 255
            channels.append(s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4)
        values.append(
            0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]
        )
    values.sort()
    median = values[len(values) // 2]
    return "#ffffff" if median < 0.22 else "#20343b"


def qr_asset(value: str, collection: str) -> str:
    """Store a QR code as compact vector artwork."""
    identifier = f"{collection}-qr-{hashlib.sha256(value.encode()).hexdigest()[:12]}"
    if identifier in assets:
        return identifier
    generated = macos_tools.qr({"text": value})
    _, data = artwork.parse_data_url(generated["src"])
    image = Image.open(io.BytesIO(data)).convert("L")
    # Trace horizontal runs along the original pixels, then simplify by merging rows.
    svg = trace_bitmap(image)
    return store_svg(
        identifier, svg, collection, "QR code", creator="Open Krikut Design Space"
    )


def trace_bitmap(image: Image.Image) -> bytes:
    """Convert a monochrome code image into vector rectangles."""
    image = image.convert("L")
    w, h = image.size
    px = image.load()
    assert px is not None
    rows: list[tuple[tuple[int, int], ...]] = []
    for y in range(h):
        runs: list[tuple[int, int]] = []
        start = -1
        for x in range(w):
            value = px[x, y]
            dark = isinstance(value, (int, float)) and value < 128
            if dark and start < 0:
                start = x
            elif not dark and start >= 0:
                runs.append((start, x))
                start = -1
        if start >= 0:
            runs.append((start, w))
        rows.append(tuple(runs))
    parts = []
    y = 0
    while y < h:
        end = y + 1
        while end < h and rows[end] == rows[y]:
            end += 1
        for x0, x1 in rows[y]:
            parts.append(f"M{x0} {y}h{x1 - x0}v{end - y}h-{x1 - x0}z")
        y = end
    return (
        f'<svg xmlns="{SVG}" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
        f'<rect width="{w}" height="{h}" fill="#ffffff"/>'
        f'<path fill="#000000" d="{"".join(parts)}"/></svg>'
    ).encode()


BARCODES: dict[str, bytes] = {}


def prepare_barcodes(values: list[str]) -> None:
    """Generate Code 128 barcodes with macOS Core Image."""
    script = r"""
import Foundation
import CoreImage
import AppKit
let input = try! JSONSerialization.jsonObject(with: FileHandle.standardInput.readDataToEndOfFile()) as! [String]
var output: [String: String] = [:]
let context = CIContext()
for text in input {
    let filter = CIFilter(name: "CICode128BarcodeGenerator")!
    filter.setValue(text.data(using: .ascii)!, forKey: "inputMessage")
    filter.setValue(10, forKey: "inputQuietSpace")
    let image = filter.outputImage!
    let cg = context.createCGImage(image, from: image.extent)!
    output[text] = NSBitmapImageRep(cgImage: cg).representation(using: .png, properties: [:])!.base64EncodedString()
}
FileHandle.standardOutput.write(try! JSONSerialization.data(withJSONObject: output))
"""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "barcode.swift"
        path.write_text(script)
        result = subprocess.run(
            ["swift", str(path)],
            input=json.dumps(sorted(set(values))).encode(),
            capture_output=True,
            check=True,
        )
    for value, encoded in json.loads(result.stdout).items():
        image = Image.open(io.BytesIO(base64.b64decode(encoded))).convert("L")
        row = image.crop((0, image.height // 2, image.width, image.height // 2 + 1))
        tall = row.resize(
            (image.width, max(1, image.width // 4)), Image.Resampling.NEAREST
        )
        BARCODES[value] = trace_bitmap(tall)


def ean13(value: str) -> tuple[bytes, str]:
    """Encode an EAN-13 barcode."""
    digits = value[:12]
    check = (
        10 - sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(digits)) % 10
    ) % 10
    digits += str(check)
    left = [
        "0001101",
        "0011001",
        "0010011",
        "0111101",
        "0100011",
        "0110001",
        "0101111",
        "0111011",
        "0110111",
        "0001011",
    ]
    parity = [
        "LLLLLL",
        "LLGLGG",
        "LLGGLG",
        "LLGGGL",
        "LGLLGG",
        "LGGLLG",
        "LGGGLL",
        "LGLGLG",
        "LGLGGL",
        "LGGLGL",
    ][int(digits[0])]
    bits = "00000000000101"
    for i, d in enumerate(digits[1:7]):
        code = left[int(d)]
        if parity[i] == "G":
            code = "".join("1" if b == "0" else "0" for b in code)[::-1]
        bits += code
    bits += "01010"
    for d in digits[7:]:
        bits += "".join("1" if b == "0" else "0" for b in left[int(d)])
    bits += "10100000000000"
    image = Image.new("L", (len(bits), 26), 255)
    for x, bit in enumerate(bits):
        if bit == "1":
            for y in range(26):
                image.putpixel((x, y), 0)
    return trace_bitmap(image), digits


def barcode_asset(
    value: str, collection: str, kind: str = "code128"
) -> tuple[str, str]:
    """Store a linear barcode."""
    identifier = (
        f"{collection}-bar-{hashlib.sha256((kind + value).encode()).hexdigest()[:12]}"
    )
    shown = value
    if kind == "ean13":
        svg, shown = ean13(value)
    else:
        svg = BARCODES[value]
    store_svg(
        identifier, svg, collection, "Barcode", creator="Open Krikut Design Space"
    )
    return identifier, shown


def register(
    identifier: str,
    name: str,
    creator: str,
    license_name: str,
    url: str,
    notice: str,
) -> None:
    """Register a collection and its license notice."""
    license_url = {"CC0 1.0": CC0, "MIT": MIT}.get(
        license_name, "https://unlicense.org/"
    )
    collections[identifier] = {
        "id": identifier,
        "name": name,
        "creator": creator,
        "license": license_name,
        "licenseUrl": license_url,
        "url": url,
        "notice": notice.strip(),
    }


def github(
    identifier: str,
    folder: str,
    name: str,
    creator: str,
    license_name: str,
    license_file: str = "LICENSE",
    extra: str = "",
) -> None:
    """Register a GitHub collection at the downloaded revision."""
    path = SRC / folder
    remote = (
        subprocess.run(
            ["git", "-C", str(path), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            check=True,
        )
        .stdout.strip()
        .removesuffix(".git")
    )
    revision = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    license_text = (path / license_file).read_text(encoding="utf-8")
    expected = "MIT License" if license_name == "MIT" else "CC0 1.0 Universal"
    if expected not in license_text:
        raise ValueError(f"Unexpected license for {folder}")
    url = f"{remote}/tree/{revision}"
    notice = (
        f"{name}\nSource: {url}\nLicense: {license_name}\n\n"
        "Adapted into editable templates for the 96 × 170 mm sheet.\n\n"  # noqa: RUF001
        + license_text
        + ("\n\n" + extra if extra else "")
    )
    register(identifier, name, creator, license_name, url, notice)


# ---------- Original designs ----------


def originals() -> None:
    """Create original organization, product, and gift label templates."""
    register(
        "original",
        "Open Krikut originals",
        "Open Krikut Design Space",
        "Unlicense",
        "",
        "Original templates created for Open Krikut Design Space.\n"
        "Dedicated to the public domain under the Unlicense.\n\n"
        + (ROOT / "LICENSE").read_text(encoding="utf-8"),
    )

    def make(name: str, category: str, objects: list[Obj], tags: str = "") -> None:
        add("original", name, name, category, objects, tags)

    # Organization
    make(
        "Storage bin label",
        "Organization",
        [
            rect(0, 0, 82, 50, "#e3f1ef", radius=4),
            rect(-29, 0, 24, 50, "#176b66", radius=4),
            rect(-20, 0, 8, 50, "#176b66"),
            text("Bin number", "01", -29, 0, 15, 16, "#ffffff"),
            text("Contents", "Craft supplies", 11, -8, 51, 13, "#164e48"),
            rect(11, 4, 48, 0.6, "#176b66"),
            text("Location", "Studio · Shelf 2", 11, 13, 48, 6, "#164e48", False),
        ],
        "box storage home",
    )
    make(
        "Moving box label",
        "Organization",
        [
            rect(0, 0, 80, 100, "#fff8eb", radius=3, stroke="#334155", strokeWidth=0.8),
            rect(0, -35, 80, 30, "#334155", radius=3),
            text("Heading", "MOVING BOX", 0, -35, 66, 9, "#ffffff"),
            text("Room", "Kitchen", 0, -9, 66, 20, "#334155"),
            text("Contents", "Dishes and glasses", 0, 11, 66, 7, "#475569", False),
            rect(0, 33, 68, 18, "#f4b942", radius=2),
            text("Handling", "FRAGILE · THIS SIDE UP", 0, 33, 60, 7, "#33280f"),
        ],
        "moving box",
    )
    make(
        "File folder label",
        "Organization",
        [
            rect(-20, -15, 38, 12, "#d9a441", radius=2),
            rect(0, 3, 82, 30, "#f6dfaa", radius=3),
            text("Folder", "Household documents", 0, -1, 70, 10, "#5c4318"),
            text("Year", "2026", 0, 11, 30, 5, "#5c4318", False),
        ],
        "office files",
    )
    make(
        "Cable label",
        "Organization",
        [
            rect(0, 0, 80, 26, "#243b53", radius=13),
            shape("ellipse", -29, 0, 15, 15, "#7dd3c7"),
            text("Number", "A", -29, 0, 7, 7, "#243b53"),
            text("Device", "USB-C charger", 7, -4, 51, 8, "#ffffff"),
            text("Details", "Desk · 2 meters", 7, 6, 45, 4.5, "#d9e2ec", False),
        ],
        "cables tech electronics",
    )
    make(
        "School name label",
        "Organization",
        [
            rect(
                0,
                0,
                78,
                34,
                "#dbeafe",
                radius=6,
                fillStyle={
                    "type": "pattern",
                    "pattern": "dots",
                    "color": "#c7ddfb",
                    "scale": 4,
                },
            ),
            shape("star", -28, 0, 13, 13, "#f59e0b"),
            text("Heading", "THIS BELONGS TO", 7, -8, 52, 4.5, "#1e3a8a"),
            text(
                "Name",
                "Jamie Lee",
                7,
                4,
                52,
                12,
                "#1e3a8a",
                font="Arial Rounded MT Bold",
            ),
        ],
        "school kids name",
    )
    make(
        "Plant care label",
        "Garden & plants",
        [
            rect(0, 0, 64, 84, "#edf4e4", radius=12, stroke="#52796f", strokeWidth=0.7),
            shape("ellipse", -5, -27, 10, 20, "#588157", rotation=-35),
            shape("ellipse", 5, -29, 10, 20, "#3a5a40", rotation=35),
            rect(0, -20, 1.2, 12, "#3a5a40"),
            text("Plant", "Basil", 0, -8, 50, 15, "#2d4a32", font="Georgia"),
            text("Light", "Full sun", 0, 10, 48, 6, "#3a5a40", False),
            text("Watering", "Water twice a week", 0, 21, 48, 6, "#3a5a40", False),
            text("Planted", "Planted: spring", 0, 32, 44, 5, "#3a5a40", False),
        ],
        "garden herb plant",
    )
    make(
        "Laundry basket label",
        "Organization",
        [
            rect(0, 0, 80, 42, "#e8e7f5", radius=3),
            rect(0, 0, 74, 36, "#e8e7f5", stroke="#6c63a6", strokeWidth=0.5, radius=2),
            text("Title", "LAUNDRY", 0, -6, 62, 13, "#4c4585"),
            text("Details", "Whites · Cold wash", 0, 10, 58, 6, "#4c4585", False),
        ],
        "clothes home",
    )
    make(
        "3D printer filament label",
        "Organization",
        [
            rect(0, 0, 82, 52, "#202a36", radius=4),
            shape("ellipse", -25, 0, 23, 23, "#f28c45"),
            shape("ellipse", -25, 0, 10, 10, "#202a36"),
            text("Material", "PLA", 12, -14, 44, 12, "#ffffff"),
            text("Color", "Orange", 12, 0, 44, 8, "#f6b27f", False),
            text(
                "Temperature",
                "Nozzle 210 °C · Bed 60 °C",
                12,
                13,
                48,
                5,
                "#ffffff",
                False,
            ),
        ],
        "3d printing filament workshop",
    )
    make(
        "Drawer contents label",
        "Organization",
        [
            rect(0, 0, 82, 30, "#f3e8d8", radius=2, stroke="#8d6e4f", strokeWidth=0.8),
            shape("ellipse", -35, 0, 3, 3, "#8d6e4f"),
            shape("ellipse", 35, 0, 3, 3, "#8d6e4f"),
            text(
                "Drawer",
                "Batteries & chargers",
                0,
                0,
                60,
                11,
                "#5b4430",
                font="Georgia",
            ),
        ],
        "drawer home",
    )
    make(
        "Mailing address label",
        "Shipping & safety",
        [
            rect(0, 0, 82, 56, "#ffffff", radius=2, stroke="#315c8c", strokeWidth=0.6),
            rect(0, -22, 82, 12, "#315c8c", radius=2),
            text("Heading", "DELIVER TO", 0, -22, 68, 5.5, "#ffffff"),
            text("Recipient", "Alex Morgan", 0, -8, 70, 10, "#20343b"),
            text(
                "Address",
                "123 Garden Street\nSpringfield, ST 12345",
                0,
                12,
                70,
                17,
                "#20343b",
                False,
            ),
        ],
        "address mail shipping",
    )
    make(
        "Bathroom toiletry label",
        "Organization",
        [
            rect(0, 0, 48, 76, "#f4f7f5", radius=20, stroke="#9bb8b0", strokeWidth=0.5),
            text("Number", "01", 0, -23, 10, 5, "#52796f", False),
            text("Contents", "HAND\nSOAP", 0, -3, 36, 25, "#315c55", font="Futura"),
            text("Details", "Refillable", 0, 23, 30, 5, "#52796f", False),
        ],
        "bathroom soap bottle",
    )
    make(
        "Weekly checklist",
        "Planner",
        [
            rect(0, 0, 72, 88, "#fffdf5", radius=4, stroke="#d6cfc0", strokeWidth=0.5),
            rect(0, -33, 72, 22, "#c96f4a", radius=4),
            text("Heading", "This week", 0, -33, 58, 11, "#ffffff", font="Georgia"),
            *[
                o
                for i, task in enumerate(
                    [
                        "Water the plants",
                        "Take out recycling",
                        "Plan meals",
                        "Call a friend",
                    ]
                )
                for o in (
                    rect(
                        -27,
                        -13 + i * 14,
                        6,
                        6,
                        "#fffdf5",
                        radius=1,
                        stroke="#c96f4a",
                        strokeWidth=0.6,
                    ),
                    text(
                        f"Task {i + 1}",
                        task,
                        4,
                        -13 + i * 14,
                        50,
                        6,
                        "#4b4038",
                        False,
                        align="left",
                    ),
                )
            ],
        ],
        "todo planner checklist",
    )

    # Products
    make(
        "Homemade jam label",
        "Products",
        [
            rect(
                0,
                0,
                80,
                56,
                "#b83b4b",
                radius=4,
                fillStyle={
                    "type": "pattern",
                    "pattern": "checker",
                    "color": "#cf5360",
                    "scale": 4,
                },
            ),
            rect(0, 0, 70, 46, "#fff8ec", radius=3),
            text("Brand", "HOMEMADE PRESERVES", 0, -15, 56, 4.5, "#8f3040"),
            text("Product", "Strawberry Jam", 0, -2, 60, 15, "#a83243", font="Georgia"),
            text("Details", "Small batch · 250 g", 0, 15, 50, 5, "#6d403d", False),
        ],
        "jam food jar",
    )
    make(
        "Scented candle label",
        "Products",
        [
            shape("ellipse", 0, 0, 68, 68, "#303c36"),
            shape(
                "ellipse", 0, 0, 61, 61, "#303c36", stroke="#d8c7a1", strokeWidth=0.5
            ),
            text("Brand", "YOUR BRAND", 0, -18, 36, 4.5, "#d8c7a1"),
            text("Scent", "Cedar &\nSage", 0, -1, 46, 24, "#fff8e8", font="Georgia"),
            text("Details", "Soy wax candle · 8 oz", 0, 19, 40, 4.5, "#d8c7a1", False),
        ],
        "candle round",
    )
    make(
        "Handmade soap label",
        "Products",
        [
            rect(0, 0, 82, 38, "#eee7f6", radius=1),
            rect(-37, 0, 3, 38, "#8e79ad"),
            rect(37, 0, 3, 38, "#8e79ad"),
            text("Brand", "HANDMADE SOAP", 0, -11, 56, 4.5, "#665184"),
            text("Product", "Lavender Oat", 0, 0, 62, 12, "#4f3d68", font="Georgia"),
            text("Weight", "Net wt. 120 g", 0, 12, 40, 4.5, "#665184", False),
        ],
        "soap cosmetic",
    )
    make(
        "Coffee bag label",
        "Products",
        [
            rect(0, 0, 62, 96, "#c8a27a", radius=3),
            rect(0, 0, 54, 88, "#f7efe1", radius=2),
            shape("ellipse", 0, -27, 13, 18, "#6f4e37", rotation=25),
            rect(0, -27, 1.3, 15, "#f7efe1", rotation=25),
            text("Brand", "MORNING ROAST", 0, -11, 46, 5, "#6f4e37"),
            text("Product", "House\nBlend", 0, 7, 44, 25, "#3f2d23", font="Georgia"),
            rect(0, 25, 30, 0.6, "#a47c59"),
            text("Details", "Medium roast\n340 g", 0, 34, 42, 10, "#6f4e37", False),
        ],
        "coffee bag",
    )
    make(
        "Bottle label",
        "Products",
        [
            rect(0, 0, 70, 110, "#183c35", radius=3),
            rect(0, 0, 62, 102, "#183c35", stroke="#c9b27c", strokeWidth=0.5, radius=2),
            text("Brand", "THE OLIVE GROVE", 0, -36, 50, 5, "#e5d5ad"),
            shape("ellipse", -5, -17, 12, 16, "#a3ad72", rotation=-25),
            shape("ellipse", 6, -15, 12, 16, "#7d8d52", rotation=25),
            text(
                "Product",
                "Extra Virgin\nOlive Oil",
                0,
                8,
                50,
                25,
                "#fff8e8",
                font="Georgia",
            ),
            text("Volume", "500 ml", 0, 36, 30, 6, "#e5d5ad", False),
        ],
        "bottle oil wine drink",
    )
    make(
        "Price tag",
        "Products",
        [
            rect(0, 0, 60, 40, "#fff1c9", radius=4, stroke="#d49b32", strokeWidth=0.7),
            text("Product", "Handmade mug", 0, -10, 50, 7, "#5e4520", False),
            text("Price", "$18", 0, 6, 40, 18, "#3d3020"),
        ],
        "price retail sale",
    )
    make(
        "Sale sticker",
        "Products",
        [
            shape("star", 0, 0, 66, 66, "#e45745"),
            shape("ellipse", 0, 2, 32, 32, "#fff4df"),
            text("Offer", "20%", 0, -2, 25, 12, "#c43d32"),
            text("Message", "OFF", 0, 9, 18, 6, "#c43d32"),
        ],
        "sale discount retail",
    )
    make(
        "Ingredients and allergens",
        "Products",
        [
            rect(0, 0, 78, 100, "#ffffff", radius=2, stroke="#333333", strokeWidth=0.6),
            text("Product", "Oat & Honey Granola", 0, -39, 68, 10, "#333333"),
            rect(0, -30, 68, 0.6, "#333333"),
            text(
                "Ingredients heading",
                "INGREDIENTS",
                0,
                -24,
                68,
                5,
                "#333333",
                align="left",
            ),
            text(
                "Ingredients",
                "Rolled oats, honey, almonds,\nsunflower oil, cinnamon, salt.",
                0,
                -11,
                68,
                14,
                "#333333",
                False,
                align="left",
            ),
            rect(0, 5, 68, 16, "#fff0d6", radius=2),
            text("Allergens", "Contains: oats and almonds", 0, 5, 62, 6, "#6b4515"),
            text(
                "Storage",
                "Store in a cool, dry place.",
                0,
                22,
                68,
                5,
                "#333333",
                False,
                align="left",
            ),
            text(
                "Best before",
                "Best before: {{Date+90}}",
                0,
                32,
                68,
                5,
                "#333333",
                False,
                align="left",
            ),
            text(
                "Maker",
                "Made by Your Kitchen",
                0,
                42,
                68,
                5,
                "#333333",
                False,
                align="left",
            ),
        ],
        "ingredients nutrition food",
    )
    make(
        "Bakery seal",
        "Products",
        [
            shape("ellipse", 0, 0, 60, 60, "#f6d8a8"),
            shape(
                "ellipse", 0, 0, 52, 52, "#fff8eb", stroke="#b87945", strokeWidth=0.5
            ),
            text("Top", "FRESHLY BAKED", 0, -12, 40, 8, "#8a512d", curve=90),
            shape("heart", 0, 0, 10, 9, "#c77d4b"),
            text("Brand", "Your Bakery", 0, 13, 38, 7, "#8a512d", font="Georgia"),
        ],
        "bakery seal food",
    )
    make(
        "Skincare label",
        "Products",
        [
            rect(0, 0, 56, 82, "#f8e9e4", radius=2),
            shape("ellipse", 0, -23, 22, 22, "#e8b8aa"),
            text(
                "Product", "Daily\nMoisturizer", 0, 0, 46, 23, "#704b45", font="Georgia"
            ),
            text("Details", "For all skin types", 0, 21, 44, 5, "#704b45", False),
            text("Volume", "50 ml", 0, 32, 25, 5, "#704b45", False),
        ],
        "cosmetic skincare",
    )
    make(
        "Care instructions",
        "Products",
        [
            rect(0, 0, 54, 76, "#eef0f2", radius=2),
            text("Heading", "CARE GUIDE", 0, -27, 44, 7, "#344054"),
            rect(0, -19, 42, 0.5, "#98a2b3"),
            text(
                "Instructions",
                "Hand wash\nin cold water\n\nLay flat to dry\n\nDo not bleach",
                0,
                7,
                44,
                43,
                "#344054",
                False,
            ),
        ],
        "care clothing instructions",
    )
    code = qr_asset("https://example.com", "original")
    make(
        "Product website QR label",
        "Products",
        [
            rect(0, 0, 82, 44, "#ffffff", radius=3, stroke="#168c85", strokeWidth=0.6),
            picture(code, 20, 0, 34, 34, "QR code"),
            text("Brand", "Your Brand", -17, -7, 38, 11, "#164e48", font="Georgia"),
            text("Message", "Scan to learn more", -17, 8, 38, 5, "#315c55", False),
        ],
        "qr website product",
    )

    # Gifts
    make(
        "Wrapped present tag",
        "Gifts",
        [
            rect(0, 0, 56, 78, "#b23a48", radius=4),
            rect(0, 0, 7, 78, "#e8c77a"),
            rect(0, -25, 56, 7, "#e8c77a"),
            shape("ellipse", -7, -28, 14, 9, "#f3dda5", rotation=-20),
            shape("ellipse", 7, -28, 14, 9, "#f3dda5", rotation=20),
            rect(0, 9, 46, 42, "#fffaf0", radius=3),
            text("Recipient", "To: Sam", 0, 0, 38, 11, "#8f2d3b", font="Georgia"),
            text(
                "Sender", "From: Alex", 0, 17, 38, 9, "#8f2d3b", False, font="Georgia"
            ),
        ],
        "gift tag present",
    )
    make(
        "Holiday gift tag",
        "Gifts",
        [
            rect(0, 0, 60, 82, "#1f4d3a", radius=28),
            shape("triangle", 0, -25, 22, 16, "#a8c69f"),
            shape("triangle", 0, -17, 30, 18, "#d5e5c8"),
            rect(0, -6, 5, 6, "#d8b67a"),
            shape("star", 0, -35, 7, 7, "#f2cc70"),
            text(
                "Greeting", "Happy\nHolidays", 0, 10, 48, 23, "#fff8e8", font="Georgia"
            ),
            text("Sender", "Love, the Morgan family", 0, 30, 44, 5, "#fff8e8", False),
        ],
        "christmas holiday winter",
    )
    make(
        "Heart gift sticker",
        "Gifts",
        [
            shape("heart", 0, 0, 72, 66, "#e88c9a"),
            shape("heart", 0, 0, 64, 58, "#fbe4e7"),
            text(
                "Message",
                "For you",
                0,
                -5,
                44,
                15,
                "#9d3d52",
                font="Georgia",
                italic=True,
            ),
            text("Sender", "with love", 0, 11, 32, 6, "#9d3d52", False),
        ],
        "love valentine heart",
    )
    make(
        "Birthday gift label",
        "Gifts",
        [
            rect(
                0,
                0,
                80,
                52,
                "#fff3d6",
                radius=6,
                fillStyle={
                    "type": "pattern",
                    "pattern": "dots",
                    "color": "#f4c96b",
                    "scale": 5,
                },
            ),
            rect(0, 0, 68, 40, "#fffdf7", radius=4),
            text(
                "Greeting", "Happy Birthday!", 0, -7, 58, 14, "#b4533c", font="Georgia"
            ),
            text("Recipient", "Enjoy your day, Taylor", 0, 10, 56, 6, "#6d5145", False),
        ],
        "birthday party",
    )
    make(
        "Wedding favor tag",
        "Gifts",
        [
            shape(
                "ellipse", 0, 0, 60, 76, "#f5f0e6", stroke="#b59f78", strokeWidth=0.7
            ),
            text("Heading", "THANK YOU", 0, -20, 36, 5, "#756344"),
            text("Names", "Emma\n& Noah", 0, -1, 44, 25, "#4d4436", font="Georgia"),
            text("Date", "{{Date}}", 0, 22, 34, 5, "#756344", False),
        ],
        "wedding favor",
    )
    make(
        "Handmade with love",
        "Gifts",
        [
            rect(0, 0, 64, 64, "#dcebe5", radius=32),
            shape("heart", 0, -15, 14, 13, "#c76565"),
            text(
                "Message",
                "Handmade\nwith love",
                0,
                3,
                46,
                22,
                "#28564d",
                font="Georgia",
            ),
            text("Maker", "by Jamie", 0, 22, 32, 5, "#28564d", False),
        ],
        "handmade craft",
    )
    make(
        "Gift certificate",
        "Gifts",
        [
            rect(0, 0, 84, 54, "#283c63", radius=3),
            rect(0, 0, 78, 48, "#283c63", radius=2, stroke="#d9c18e", strokeWidth=0.4),
            text("Heading", "GIFT CERTIFICATE", 0, -15, 66, 6, "#f3e5c3"),
            text("Value", "$25", 0, 0, 40, 17, "#ffffff", font="Georgia"),
            text(
                "Details",
                "Your Shop · Valid until {{Date+365}}",
                0,
                16,
                66,
                4.5,
                "#f3e5c3",
                False,
            ),
        ],
        "voucher coupon certificate",
    )
    make(
        "Baby shower favor",
        "Gifts",
        [
            rect(0, 0, 62, 70, "#e4f0f5", radius=10),
            shape("ellipse", -7, -18, 16, 12, "#ffffff"),
            shape("ellipse", 3, -21, 20, 17, "#ffffff"),
            shape("ellipse", 12, -17, 14, 10, "#ffffff"),
            text(
                "Message",
                "Welcome,\nlittle one",
                0,
                3,
                50,
                22,
                "#3e6475",
                font="Georgia",
            ),
            text("Name", "Baby Robin", 0, 25, 42, 6, "#3e6475", False),
        ],
        "baby shower",
    )
    make(
        "Holiday cookie bag label",
        "Gifts",
        [
            rect(0, 0, 82, 40, "#315c46", radius=2),
            rect(0, -16, 82, 3, "#d9b96e"),
            rect(0, 16, 82, 3, "#d9b96e"),
            text(
                "Product", "Holiday Cookies", 0, -4, 70, 13, "#fff8e8", font="Georgia"
            ),
            text("Message", "Baked with love", 0, 9, 50, 5, "#f1dfb5", False),
        ],
        "cookies christmas food gift",
    )
    make(
        "Gift exchange ticket",
        "Gifts",
        [
            rect(0, 0, 84, 36, "#f2b880", radius=4),
            rect(17, 0, 0.6, 28, "#fff4e6"),
            text("Heading", "GIFT EXCHANGE", -13, -6, 48, 8, "#633c24"),
            text("Recipient", "For: Morgan", -13, 7, 46, 7, "#633c24", False),
            text("Number", "07", 29, 0, 15, 15, "#633c24"),
        ],
        "ticket party exchange",
    )
    make(
        "Thank you card",
        "Cards",
        [
            rect(0, 0, 72, 96, "#f3eadf", radius=2),
            rect(0, 0, 64, 88, "#f3eadf", stroke="#a68b6d", strokeWidth=0.4),
            shape("ellipse", -8, -27, 10, 10, "#d99b83"),
            shape("ellipse", 3, -30, 12, 12, "#e7bd83"),
            shape("ellipse", 10, -23, 9, 9, "#9eae8d"),
            text("Greeting", "Thank you", 0, -8, 54, 15, "#5d4938", font="Georgia"),
            text(
                "Message",
                "Your kindness means\nso much to me.",
                0,
                13,
                52,
                14,
                "#5d4938",
                False,
            ),
            text("Sender", "With gratitude, Alex", 0, 33, 50, 5, "#5d4938", False),
        ],
        "card thanks",
    )


# ---------- niimai ----------


def niimai() -> None:
    """Convert niimai label definitions and their Phosphor icons."""
    phosphor = (SRC / "phosphor-LICENSE").read_text(encoding="utf-8")
    github(
        "niimai",
        "niimai",
        "niimai",
        "Anam Ahmed",
        "MIT",
        extra="Icons: Phosphor Icons (https://phosphoricons.com)\n\n" + phosphor,
    )
    data = json.loads((SRC / "niimai.json").read_text(encoding="utf-8"))
    cats = {c["id"]: c for c in data["CATEGORIES"]}
    icons = json.loads((SRC / "niimai/src/templates/icon-shapes.json").read_text())
    mapping = json.loads((SRC / "niimai/src/templates/kind-icons.json").read_text())
    category_map = {
        "kitchen": "Kitchen & pantry",
        "spices": "Kitchen & pantry",
        "home": "Organization",
        "office": "Organization",
        "tech": "Organization",
        "shipping": "Shipping & safety",
        "retail": "Products",
        "inventory": "Organization",
        "moving": "Organization",
        "school": "Organization",
        "health": "Organization",
        "garden": "Garden & plants",
        "events": "Gifts",
        "workshop": "Organization",
        "lab": "Organization",
        "safety": "Shipping & safety",
        "media": "Organization",
        "personal": "Organization",
        "makers": "Products",
        "travel": "Organization",
        "perfume": "Products",
        "electronics": "Organization",
    }
    palettes = {
        "kitchen": ("#fff8e8", "#6b4f2a"),
        "spices": ("#fbeee3", "#9a4b2c"),
        "home": ("#e8f2ed", "#2f6656"),
        "office": ("#eaf0f7", "#31577f"),
        "tech": ("#e8edf1", "#30485c"),
        "shipping": ("#fff5dc", "#755b22"),
        "retail": ("#fff0ef", "#9d4141"),
        "inventory": ("#edf1f3", "#3d5360"),
        "moving": ("#f3e6d3", "#6e4d2d"),
        "school": ("#fff3c9", "#765b16"),
        "health": ("#e8f4f5", "#286b72"),
        "garden": ("#edf3df", "#496b32"),
        "events": ("#f8eaf0", "#8c4265"),
        "workshop": ("#eeeeea", "#4c4c45"),
        "lab": ("#edf0fa", "#414f8c"),
        "safety": ("#ffe066", "#3d3100"),
        "media": ("#f1ebf6", "#654b80"),
        "personal": ("#fceee9", "#965644"),
        "makers": ("#f7f0e5", "#76543d"),
        "travel": ("#e5f2f8", "#32677f"),
        "perfume": ("#f6edf2", "#76516b"),
        "electronics": ("#e6f0ed", "#285e59"),
    }
    serif = {
        "Fraunces",
        "Playfair Display",
        "Merriweather",
        "DM Serif Display",
        "Cormorant Garamond",
    }
    mono = {"JetBrains Mono", "Roboto Mono", "Space Mono"}
    for k in data["KINDS"]:
        c = cats[k["category"]]
        bg, ink = palettes[k["category"]]
        style = k.get("style", c.get("style", "plain"))
        if style == "warning":
            bg, ink = "#ffe066", "#3d3100"
        font = (
            "Georgia"
            if c["font"] in serif
            else "Courier New"
            if c["font"] in mono
            else "Arial"
        )
        if c["font"] == "Caveat":
            font = "Bradley Hand"
        title = k["title"].upper() if c.get("upper") else k["title"]
        lines = k.get("lines", [])
        code = k.get("code")
        linear = bool(code and code["type"] != "qr")
        h = 52 if linear else 40
        objects = [
            rect(
                0,
                0,
                80,
                h,
                bg,
                radius=3,
                stroke=ink,
                strokeWidth=1.2 if style == "warning" else 0.5,
            )
        ]
        left, right = -35.0, 35.0
        top, bottom = -h / 2 + 4, h / 2 - 4
        if linear:
            asset, shown = barcode_asset(code["value"], "niimai", code["type"])
            objects.append(picture(asset, 0, 10, 64, 15, "Barcode", stretch=True))
            objects.append(
                text("Code", shown, 0, 21, 50, 4, ink, False, font="Courier New")
            )
            bottom = 0
        elif code:
            asset = qr_asset(code["value"], "niimai")
            objects.append(picture(asset, 20, 0, 30, 30, "QR code"))
            right = 2
        icon = mapping.get(k["id"])
        if icon and icon in icons and not code:
            asset_id = f"niimai-icon-{slug(icon)}-{ink[1:]}"
            svg = (
                f'<svg xmlns="{SVG}" viewBox="0 0 256 256" width="256" height="256">'
                f'<g fill="{ink}">{icons[icon]}</g></svg>'
            ).encode()
            store_svg(
                asset_id,
                svg,
                "niimai",
                icon,
                creator="Phosphor Icons",
                url="https://phosphoricons.com",
            )
            size = 17 if linear else 19
            objects.append(
                picture(asset_id, -25.5, (top + bottom) / 2, size, size, "Icon")
            )
            left = -12
        cx = (left + right) / 2
        width = right - left
        align = "left" if left != -35 or (code and code["type"] == "qr") else "center"
        rows: list[tuple[str, str, float]] = []
        if k.get("pre"):
            rows.append(("Heading", k["pre"], 0.55))
        rows.append(("Title", wrap(title, 24), 1.6))
        for i, line in enumerate(lines):
            rows.append((f"Detail {i + 1}", line, 0.7))
        total = sum(r[2] for r in rows)
        available = bottom - top
        unit = min(7.0, available / total)
        y = (top + bottom) / 2 - total * unit / 2
        for name, value, weight in rows:
            rh = weight * unit
            is_title = name == "Title"
            objects.append(
                text(
                    name,
                    value,
                    cx,
                    y + rh / 2,
                    width,
                    rh * 0.82,
                    ink,
                    is_title,
                    font=font if is_title else "Arial",
                    align=align,
                )
            )
            y += rh
        if style == "divider" and lines:
            # Place the divider in the gap between the title and the first detail.
            heading = next(o for o in objects if o.get("name") == "Title")
            detail = next(o for o in objects if o.get("name") == "Detail 1")
            heading["h"] *= 0.78
            heading["y"] -= unit * 0.12
            detail_shift = unit * 0.10
            for o in objects:
                if o.get("name", "").startswith("Detail "):
                    o["y"] += detail_shift
            middle = (
                heading["y"] + heading["h"] / 2 + detail["y"] - detail["h"] / 2
            ) / 2
            objects.append(rect(cx, middle, width, 0.5, ink))
        add(
            "niimai",
            k["id"],
            k["name"],
            category_map[k["category"]],
            objects,
            c["name"],
            collections["niimai"]["url"] + "/src/templates",
        )


# ---------- Free Pantry Label Kit ----------


class Node:
    """Minimal HTML element for reading label sheets."""

    def __init__(self, tag: str = "", attrs: dict[str, str] | None = None) -> None:
        """Initialize an element."""
        self.tag = tag
        self.attrs = attrs or {}
        self.children: list[Node | str] = []

    def has(self, cls: str) -> bool:
        """Check whether the element has a CSS class."""
        return cls in self.attrs.get("class", "").split()

    def find_all(self, cls: str = "", tag: str = "") -> list[Node]:
        """Find descendant elements by class or tag."""
        found: list[Node] = []
        for child in self.children:
            if isinstance(child, Node):
                if (not cls or child.has(cls)) and (not tag or child.tag == tag):
                    found.append(child)
                found.extend(child.find_all(cls, tag))
        return found

    def one(self, cls: str = "", tag: str = "") -> Node:
        """Find the first matching descendant."""
        found = self.find_all(cls, tag)
        return found[0] if found else Node()

    def content(self) -> str:
        """Return normalized text content."""
        return " ".join(
            "".join(
                c.content() if isinstance(c, Node) else c for c in self.children
            ).split()
        )


class Parser(HTMLParser):
    """Parse the simple HTML used by the pantry label sheets."""

    def __init__(self, source: str) -> None:
        """Build an element tree."""
        super().__init__(convert_charrefs=True)
        self.root = Node()
        self.stack = [self.root]
        self.feed(source)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Open an element."""
        node = Node(tag, {k: v or "" for k, v in attrs})
        self.stack[-1].children.append(node)
        if tag not in {"br", "meta", "link", "img", "hr", "input"}:
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        """Close an element."""
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data: str) -> None:
        """Add text."""
        self.stack[-1].children.append(data)


def field_rows(
    objects: list[Obj], fields: list[str], start: float, step: float, ink: str
) -> None:
    """Add editable write-in fields."""
    for i, field in enumerate(fields):
        y = start + i * step
        label = field[:1].upper() + field[1:]
        value = (
            "{{Date}}" if field in {"refilled", "made on", "date in"} else "__________"
        )
        objects.append(
            text(
                label,
                f"{label}: {value}",
                0,
                y,
                68,
                min(5, step - 1),
                ink,
                False,
                align="left",
            )
        )


def pantry() -> None:
    """Convert the Free Pantry Label Kit sheets into individual labels."""
    github(
        "pantry",
        "free-pantry-label-kit",
        "Free Pantry Label Kit",
        "Asdale Dynamics, LLC",
        "MIT",
    )
    paper, ink, soft = "#fffdf7", "#3d3226", "#6b5d4d"
    accent, tint, line = "#b0543f", "#f6efe3", "#c9bba7"
    base = collections["pantry"]["url"] + "/src/sheets/"

    for filename in [
        "jar-labels-plain",
        "jar-labels-script",
        "canister-labels-plain",
        "canister-labels-script",
        "freezer-date-labels",
        "batch-meal-labels",
        "spice-blend-cards",
        "baking-mix-cards",
        "write-in-refill-cards",
    ]:
        root = Parser(
            (SRC / "free-pantry-label-kit/src/sheets" / f"{filename}.html").read_text()
        ).root
        seen: set[str] = set()
        kind = filename.split("-")[0]
        cls = (
            "jar"
            if kind in {"jar", "canister"}
            else ("lab" if kind in {"freezer", "batch"} else "card")
        )
        for index, card in enumerate(root.find_all(cls)):
            signature = card.content()
            if signature in seen:
                continue
            seen.add(signature)
            fields = [f.content() for f in card.find_all("k")]
            objects: list[Obj]
            if cls == "jar":
                title = card.one("front").content()
                script = filename.endswith("script")
                canister = kind == "canister"
                w = 82 if canister else 64
                objects = [
                    rect(
                        0,
                        0,
                        w,
                        50,
                        paper,
                        radius=8 if canister else 2,
                        stroke=accent,
                        strokeWidth=0.5,
                    ),
                    rect(0, -12, w - 3, 23, tint, radius=6 if canister else 1),
                    text(
                        "Title",
                        title if script else title.upper(),
                        0,
                        -12,
                        w - 12,
                        13,
                        ink,
                        not script,
                        font="Snell Roundhand" if script else "Arial",
                    ),
                    rect(0, 1, w - 8, 0.5, "#5a7d63"),
                ]
                for i, field in enumerate(fields):
                    label = field[:1].upper() + field[1:]
                    value = "{{Date}}" if field == "refilled" else "__________"
                    objects.append(
                        text(
                            label,
                            f"{label}: {value}",
                            0,
                            9 + i * 10,
                            w - 12,
                            5,
                            soft,
                            False,
                            align="left",
                        )
                    )
                name = f"{title} {kind}" + (" (script)" if script else "")
            elif kind == "freezer":
                title = card.one("cat").content()
                objects = [
                    rect(
                        0, 0, 80, 54, paper, radius=3, stroke="#6b9bb0", strokeWidth=0.5
                    ),
                    rect(0, -19, 80, 16, "#3f7188", radius=3),
                    text("Category", title, 0, -19, 68, 8, "#ffffff"),
                    text(
                        "Storage time",
                        card.one("within").content(),
                        0,
                        -6,
                        68,
                        5,
                        "#3f7188",
                    ),
                ]
                field_rows(objects, fields, 4, 8, ink)
                name = f"Freezer: {title}"
            elif kind == "batch":
                title = card.one(tag="h2").content()
                objects = [
                    rect(0, 0, 80, 88, paper, radius=3, stroke=accent, strokeWidth=0.5),
                    text("Meal", title, 0, -32, 68, 12, ink),
                    text(
                        "Servings",
                        card.one("serves").content(),
                        0,
                        -21,
                        68,
                        5,
                        soft,
                        False,
                    ),
                    rect(0, -15, 68, 0.5, line),
                ]
                field_rows(objects, fields, -8, 9, ink)
                objects += [
                    rect(0, 28, 72, 24, tint, radius=2),
                    text(
                        "Reheating",
                        wrap(card.one("reheat").content(), 34),
                        0,
                        28,
                        64,
                        18,
                        ink,
                        False,
                    ),
                ]
                name = f"Batch meal: {title}"
            elif kind == "write":
                title = card.one(tag="h2").content()
                objects = [
                    rect(0, 0, 80, 64, paper, radius=3, stroke=accent, strokeWidth=0.5),
                    text("Title", title, 0, -22, 68, 10, accent),
                ]
                field_rows(objects, fields, -8, 9, ink)
                objects.append(
                    text("Note", card.one("strip").content(), 0, 26, 68, 4, soft, False)
                )
                name = title
            else:
                front, back = card.one("front"), card.one("back")
                title = front.one(tag="h2").content()
                ingredients = "\n".join(
                    wrap(li.content(), 42) for li in back.find_all(tag="li")
                )
                objects = [
                    rect(
                        0, 0, 80, 132, paper, radius=3, stroke=accent, strokeWidth=0.5
                    ),
                    rect(0, -43, 77, 43, tint, radius=2),
                    text("Title", wrap(title, 20), 0, -52, 66, 16, ink, font="Georgia"),
                    text("Badge", front.one("badge").content(), 0, -37, 64, 5, accent),
                    text(
                        "Hint",
                        wrap(front.one("hint").content(), 38),
                        0,
                        -28,
                        64,
                        9,
                        soft,
                        False,
                    ),
                    text(
                        "Ingredients heading",
                        back.one(tag="h3").content(),
                        0,
                        -14,
                        68,
                        5,
                        soft,
                    ),
                    text(
                        "Ingredients",
                        ingredients,
                        0,
                        15,
                        68,
                        46,
                        ink,
                        False,
                        align="left",
                    ),
                    text(
                        "Instructions",
                        wrap(back.one("mk").content(), 42),
                        0,
                        51,
                        68,
                        22,
                        soft,
                        False,
                        align="left",
                    ),
                ]
                name = title
            add(
                "pantry",
                f"{filename}-{index + 1}",
                name,
                "Kitchen & pantry",
                objects,
                f"pantry kitchen {kind}",
                base + filename + ".html",
            )


# ---------- Thank Finch ----------


def thankfinch() -> None:
    """Convert Thank Finch thank-you sticker presets."""
    github("thankfinch", "thankfinch", "Thank Finch", "Matthew Pitts", "MIT")
    source = (SRC / "thankfinch/src/renderer/designs.js").read_text(encoding="utf-8")
    block = source.split("export const PRESETS = [", 1)[1].split("\n];", 1)[0]
    fonts = {
        "script": "Snell Roundhand",
        "serif": "Georgia",
        "round": "Arial Rounded MT Bold",
        "sans": "Arial",
    }
    for line in block.splitlines():
        d = dict(re.findall(r'(\w+):\s*"([^"]*)"', line))
        if not d:
            continue
        bg, ink, accent = d["bg"], d["ink"], d["accent"]
        objects = [shape("ellipse", 0, 0, 66, 66, bg)]
        if d["border"] in {"line", "double"}:
            objects.append(
                shape("ellipse", 0, 0, 59, 59, bg, stroke=accent, strokeWidth=0.6)
            )
        if d["border"] == "double":
            objects.append(
                shape("ellipse", 0, 0, 55, 55, bg, stroke=accent, strokeWidth=0.5)
            )
        if d["border"] == "dots":
            for i in range(24):
                a = i * math.tau / 24
                objects.append(
                    shape(
                        "ellipse", 29 * math.cos(a), 29 * math.sin(a), 1.5, 1.5, accent
                    )
                )
        motif = d["motif"]
        if motif != "none":
            objects.append(
                shape("heart" if motif == "heart" else "star", 0, -16, 11, 11, accent)
            )
        headline = d["headline"]
        if len(headline) > 14:
            headline = wrap(headline, 12)
        objects.append(
            text(
                "Headline",
                headline,
                0,
                0 if motif != "none" else -5,
                48,
                17 if "\n" in headline else 14,
                ink,
                d["font"] in {"round", "sans"},
                font=fonts[d["font"]],
            )
        )
        objects.append(
            text(
                "Subline",
                wrap(d["subline"], 24),
                0,
                15 if motif != "none" else 12,
                42,
                10,
                ink,
                False,
            )
        )
        add(
            "thankfinch",
            d["preset"],
            f"{d['name']} thank-you sticker",
            "Gifts",
            objects,
            "thank you sticker packaging",
            collections["thankfinch"]["url"] + "/src/renderer/designs.js",
        )


# ---------- Kenney ----------


def kenney() -> None:
    """Convert Kenney UI artwork into editable stickers and labels."""
    packs = [
        ("kenney", "kenney", "Kenney UI Pack", "https://kenney.nl/assets/ui-pack"),
        (
            "kenney-adventure",
            "ui-pack-adventure",
            "Kenney UI Pack Adventure",
            "https://kenney.nl/assets/ui-pack-adventure",
        ),
    ]
    for identifier, folder, name, url in packs:
        notice = (SRC / folder / "License.txt").read_text(encoding="utf-8")
        if "CC0" not in notice:
            raise ValueError(f"Unexpected license for {folder}")
        register(
            identifier,
            name,
            "Kenney (www.kenney.nl)",
            "CC0 1.0",
            url,
            f"{name}\nSource: {url}\n\nAdapted into editable templates for the "
            f"96 × 170 mm sheet.\n\n{notice.strip()}",  # noqa: RUF001
        )

    messages = {
        "Blue": [
            ("Organization", "My things"),
            ("Planner", "Today"),
            ("Gifts", "For you"),
            ("Celebrations", "Well done!"),
        ],
        "Green": [
            ("Garden & plants", "Grow & bloom"),
            ("Organization", "Recycle"),
            ("Products", "Fresh & natural"),
            ("Celebrations", "You did it!"),
        ],
        "Grey": [
            ("Organization", "Storage"),
            ("Planner", "Notes"),
            ("Products", "New arrival"),
            ("Organization", "Keep"),
        ],
        "Red": [
            ("Shipping & safety", "Handle with care"),
            ("Gifts", "Open me"),
            ("Products", "Special offer"),
            ("Celebrations", "Celebrate!"),
        ],
        "Yellow": [
            ("Planner", "Remember"),
            ("Celebrations", "Superstar"),
            ("Gifts", "A surprise"),
            ("Organization", "Important"),
        ],
    }
    styles = [
        ("button_rectangle_depth_flat", "label"),
        ("button_rectangle_gloss", "glossy label"),
        ("button_round_depth_flat", "round sticker"),
        ("button_square_border", "square sticker"),
    ]
    for color_name, entries in messages.items():
        for (style, description), (category, message) in zip(
            styles, entries, strict=True
        ):
            path = SRC / "kenney/Vector" / color_name / f"{style}.svg"
            name = f"{color_name} {description}"
            asset = store_svg(
                f"kenney-{color_name.lower()}-{style}",
                path.read_bytes(),
                "kenney",
                name,
                crop=True,
            )
            art = picture(asset, 0, 0, 80 if "rectangle" in style else 60, 60)
            ink = ink_for(asset)
            rectangle = "rectangle" in style
            objects = [
                art,
                text(
                    "Text",
                    message if rectangle else wrap(message, 11),
                    0,
                    -art["h"] * 0.04,
                    art["w"] * (0.78 if rectangle else 0.68),
                    art["h"] * (0.48 if rectangle else 0.35),
                    ink,
                ),
            ]
            add(
                "kenney",
                f"{color_name}-{style}",
                name,
                category,
                objects,
                f"kenney {color_name} sticker",
            )
        path = SRC / "kenney/Vector" / color_name / "star.svg"
        asset = store_svg(
            f"kenney-{color_name.lower()}-star",
            path.read_bytes(),
            "kenney",
            f"{color_name} star",
            crop=True,
        )
        art = picture(asset, 0, 0, 60, 60)
        add(
            "kenney",
            f"{color_name}-star",
            f"{color_name} star sticker",
            "Celebrations",
            [art, text("Text", "1st", 0, 0, 24, 13, ink_for(asset))],
            "kenney star award",
        )

    selected = [
        "banner_classic_curtain",
        "banner_hanging",
        "banner_modern",
        "button_brown",
        "button_grey",
        "button_red",
        "hexagon_brown",
        "hexagon_grey",
        "hexagon_grey_green",
        "hexagon_grey_red",
        "panel_border_brown",
        "panel_border_grey",
        "panel_brown",
        "panel_brown_corners_a",
        "panel_brown_dark",
        "panel_brown_dark_corners_a",
        "panel_grey",
        "panel_grey_blue",
        "panel_grey_dark",
        "panel_grey_green",
        "panel_grey_red",
        "panel_grid_paper",
        "round_brown",
        "round_brown_dark",
        "round_grey",
        "round_grey_detailed_green",
    ]
    captions = [
        "Adventure awaits",
        "Welcome",
        "Treasure",
        "Explore",
        "Remember",
        "Warning",
        "Quest complete",
        "Level up",
        "Well done",
        "Brave explorer",
        "My collection",
        "Notes",
        "Treasure map",
        "Keep safe",
        "Secret stash",
        "Lost & found",
        "Supplies",
        "Save point",
        "Do not open",
        "Camp supplies",
        "Handle with care",
        "Today's quest",
        "Champion",
        "Explorer",
        "Top prize",
        "Mission complete",
    ]
    for stem, caption in zip(selected, captions, strict=True):
        path = SRC / "ui-pack-adventure/Vector" / f"{stem}.svg"
        name = stem.replace("_", " ").capitalize()
        asset = store_svg(
            f"kenney-adventure-{stem}",
            path.read_bytes(),
            "kenney-adventure",
            name,
            crop=True,
        )
        art = picture(asset, 0, 0, 80, 70)
        wide = art["w"] / art["h"] > 2.5
        ink = ink_for(asset)
        category = (
            "Planner"
            if "grid" in stem
            else (
                "Celebrations"
                if stem.startswith(("round", "hexagon"))
                else "Decorative stickers"
            )
        )
        add(
            "kenney-adventure",
            stem,
            f"Adventure {name.lower()}",
            category,
            [
                art,
                text(
                    "Text",
                    caption if wide else wrap(caption, 11),
                    0,
                    0,
                    art["w"] * 0.64,
                    art["h"] * (0.45 if wide else 0.36),
                    ink,
                    font="Georgia",
                ),
            ],
            "kenney adventure game sticker",
        )


# ---------- Openclipart ----------

# Index in the collected list -> text area as fractions of the cropped artwork.
OC_TEXT: dict[int, tuple[float, float, float, float, str]] = {
    0: (0.50, 0.82, 0.82, 0.18, "Your product"),
    2: (0.50, 0.64, 0.62, 0.30, "Herbal tonic"),
    3: (0.43, 0.4, 0.55, 0.25, "Fresh pick"),
    5: (0.50, 0.38, 0.48, 0.35, "A memory"),
    7: (0.54, 0.68, 0.6, 0.22, "Your address"),
    13: (0.50, 0.50, 0.52, 0.32, "For you"),
    14: (0.36, 0.52, 0.52, 0.3, "To: Sam"),
    15: (0.50, 0.50, 0.80, 0.48, "Your message"),
    16: (0.50, 0.50, 0.62, 0.42, "Your message"),
    17: (0.50, 0.50, 0.80, 0.48, "Your message"),
    20: (0.50, 0.50, 0.65, 0.35, "Welcome"),
    21: (0.48, 0.32, 0.52, 0.22, "Hello"),
    22: (0.50, 0.48, 0.72, 0.35, "Celebrate"),
    23: (0.50, 0.50, 0.80, 0.45, "Your message"),
    25: (0.5, 0.4, 0.38, 0.2, "Your text"),
    26: (0.50, 0.72, 0.48, 0.15, "Your name"),
    28: (0.50, 0.62, 0.65, 0.25, "Your name"),
    29: (0.50, 0.68, 0.55, 0.16, "Your name"),
    34: (0.50, 0.50, 0.60, 0.30, "$10"),
    35: (0.50, 0.34, 0.52, 0.25, "$10"),
    37: (0.53, 0.55, 0.36, 0.18, "Alex"),
    39: (0.5, 0.6, 0.6, 0.22, "Alex"),
    40: (0.50, 0.72, 0.55, 0.15, "Your name"),
    42: (0.30, 0.72, 0.38, 0.18, "For you"),
    46: (0.26, 0.36, 0.17, 0.15, "Hi!"),
    47: (0.50, 0.42, 0.70, 0.35, "Hello!"),
    48: (0.50, 0.42, 0.70, 0.35, "Hello!"),
    49: (0.50, 0.42, 0.70, 0.35, "Hello!"),
    51: (0.48, 0.46, 0.65, 0.35, "Remember"),
    52: (0.50, 0.46, 0.70, 0.35, "Today"),
    53: (0.50, 0.46, 0.70, 0.35, "Notes"),
    54: (0.48, 0.45, 0.55, 0.28, "To do"),
    55: (0.46, 0.46, 0.65, 0.35, "Call me"),
    56: (0.50, 0.48, 0.65, 0.35, "Notes"),
    57: (0.50, 0.43, 0.62, 0.35, "Award"),
    58: (0.52, 0.6, 0.4, 0.25, "Hello!"),
    59: (0.55, 0.60, 0.40, 0.20, "Recipe"),
    60: (0.50, 0.50, 0.65, 0.35, "New!"),
    61: (0.50, 0.50, 0.75, 0.40, "Your note"),
    63: (0.75, 0.24, 0.25, 0.13, "For you"),
    64: (0.50, 0.36, 0.60, 0.22, "Winner"),
    65: (0.50, 0.36, 0.60, 0.22, "Winner"),
    66: (0.50, 0.36, 0.65, 0.22, "Winner"),
    67: (0.50, 0.36, 0.60, 0.22, "Winner"),
    68: (0.50, 0.36, 0.65, 0.22, "Winner"),
    69: (0.50, 0.36, 0.65, 0.22, "Winner"),
    70: (0.50, 0.50, 0.65, 0.40, "Your message"),
    71: (0.5, 0.46, 0.7, 0.09, "Welcome"),
    72: (0.5, 0.42, 0.7, 0.09, "Welcome"),
    73: (0.50, 0.50, 0.60, 0.40, "Your message"),
    74: (0.47, 0.5, 0.6, 0.36, "Your message"),
    75: (0.50, 0.50, 0.60, 0.35, "Your message"),
}


def openclipart() -> None:
    """Convert individually verified CC0 Openclipart artwork."""
    items = json.loads((SRC / "oc.json").read_text(encoding="utf-8"))
    register(
        "openclipart",
        "Openclipart",
        "Openclipart contributors",
        "CC0 1.0",
        "https://openclipart.org",
        "",
    )
    notices = []
    seen: set[str] = set()
    for i, item in enumerate(items):
        if item.get("license") != CC0:
            raise ValueError(f"Unverified Openclipart license: {item['id']}")
        path = SRC / "oc" / f"{item['id']}.svg"
        title = item["title"].strip()
        try:
            asset = store_svg(
                f"openclipart-{item['id']}",
                path.read_bytes(),
                "openclipart",
                title,
                crop=True,
                creator=item["creator"],
                url=item["url"],
            )
        except ValueError as error:
            sys.stderr.write(f"Skipping Openclipart {item['id']}: {error}\n")
            continue
        digest = hashlib.sha256(assets[asset]["svg"].encode()).hexdigest()
        if digest in seen:
            del assets[asset]
            continue
        seen.add(digest)
        art = picture(asset, 0, 0, 80, 80)
        category = item["category"]
        if i in OC_TEXT:
            fx, fy, fw, fh, value = OC_TEXT[i]
            ink = ink_for(asset, fx, fy, fw * 0.7, fh * 0.7)
            objects = [
                art,
                text(
                    "Text",
                    wrap(value, 14) if fw * art["w"] < fh * art["h"] * 2 else value,
                    (fx - 0.5) * art["w"],
                    (fy - 0.5) * art["h"],
                    fw * art["w"],
                    fh * art["h"],
                    ink,
                    font="Georgia",
                ),
            ]
        else:
            # Artwork that already contains lettering gets a separate editable caption.
            art = picture(asset, 0, -7, 68, 58)
            height = art["h"] + 27
            objects = [
                rect(0, 0, 76, height, "#fffaf0", radius=4),
                {**art, "y": -height / 2 + 5 + art["h"] / 2},
                text(
                    "Caption",
                    "A special sticker",
                    0,
                    height / 2 - 8,
                    64,
                    8,
                    "#20343b",
                    font="Georgia",
                ),
            ]
        add(
            "openclipart",
            item["id"],
            title,
            category,
            objects,
            item.get("query", ""),
            item["url"],
        )
        notices.append(f"- {title} — {item['creator']} — CC0 1.0 — {item['url']}")
    collections["openclipart"]["notice"] = (
        "Openclipart\nEach included artwork was verified as CC0 1.0 Universal "
        f"on its Openclipart detail page.\n{CC0}\n\n"
        "Artwork was cropped to its visible bounds and combined with editable text.\n\n"
        + "\n".join(notices)
    )


# ---------- Additional collections ----------


def cropped(
    data: bytes, box: tuple[float, float, float, float], remove_text: bool = False
) -> bytes:
    """Extract one label from a source sheet."""
    root = ET.fromstring(data)
    x, y, w, h = box
    root.set("viewBox", f"{x:g} {y:g} {w:g} {h:g}")
    root.set("width", f"{w:g}")
    root.set("height", f"{h:g}")
    root.attrib.pop("preserveAspectRatio", None)
    if remove_text:
        for parent in list(root.iter()):
            for child in list(parent):
                if child.tag == f"{{{SVG}}}text":
                    parent.remove(child)
    return ET.tostring(root, encoding="utf-8")


def additional() -> None:
    """Convert smaller collections of tags, storage labels, and educational stickers."""
    github("svghub", "SVGhub", "SVGhub", "allthebets and friends", "CC0 1.0")
    variants = [
        ("BasicTag.svg", "Red gift tag", "Gifts", "For you"),
        ("BasicTag_25px.svg", "Rounded gift tag", "Gifts", "With love"),
        ("SpeechBubble/SpeechBubble.svg", "Speech bubble", "Planner", "Hello there!"),
        (
            "SpeechBubble/SpeechBubble_nofill.svg",
            "Outlined speech bubble",
            "Planner",
            "Your note",
        ),
    ]
    for index, (filename, name, category, value) in enumerate(variants):
        data = (SRC / "SVGhub/SVGs" / filename).read_text(encoding="utf-8")
        asset = store_svg(f"svghub-{index}", data.encode(), "svghub", name, crop=True)
        art = picture(asset, 0, 0, 76, 76)
        tag = filename.startswith("BasicTag")
        ink = ink_for(asset)
        add(
            "svghub",
            str(index + 1),
            name,
            category,
            [
                art,
                text(
                    "Text",
                    value,
                    0,
                    art["h"] * (0.08 if tag else -0.08),
                    art["w"] * 0.76,
                    art["h"] * (0.25 if tag else 0.38),
                    ink,
                ),
            ],
            "tag bubble",
            collections["svghub"]["url"] + "/SVGs/" + filename,
        )

    github("floppy", "floppy-label", "Floppy Disk Labels", "matal3a0", "CC0 1.0")
    data = (SRC / "floppy-label/floppy_ label_3x2.svg").read_bytes()
    x, y = 4.3570697 + 23.185873, 17.95274 + 23.921932
    asset = store_svg(
        "floppy-label", cropped(data, (x, y, 70, 70)), "floppy", "Floppy disk label"
    )
    add(
        "floppy",
        "disk",
        "Floppy disk label",
        "Organization",
        [
            picture(asset, 0, 0, 70, 70),
            text("Disk title", "DISK 01", -18, -25, 26, 7, "#ffffff", align="left"),
            text("Contents", "Family photos", 0, -3, 58, 12, "#20343b"),
            text("Details", "Backup · {{Date}}", 0, 14, 58, 6, "#20343b", False),
        ],
        "floppy disk retro computer",
    )

    github("circuits", "circuitStickers", "Circuit Stickers", "morganrstewart", "MIT")
    names = {
        "LED": "LED symbol",
        "SPST-MOM-Black": "Black push switch",
        "SPST-MOM-Blue": "Blue push switch",
        "SPST-MOM-Green": "Green push switch",
        "SPST-MOM-Red": "Red push switch",
        "battery": "Battery",
        "blue_led": "Blue LED",
        "diode": "Diode",
        "red": "Red LED",
        "resistor": "Resistor",
        "switch": "Switch",
    }
    for path in sorted((SRC / "circuitStickers/svgFiles").glob("*.svg")):
        name = names.get(path.stem, path.stem)
        asset = store_svg(
            f"circuits-{slug(path.stem)}",
            path.read_bytes(),
            "circuits",
            name,
            crop=True,
        )
        add(
            "circuits",
            path.stem,
            name,
            "Education",
            [
                rect(
                    0, 0, 56, 44, "#ffffff", radius=3, stroke="#52616b", strokeWidth=0.4
                ),
                picture(asset, 0, -5, 42, 25),
                text("Label", name, 0, 14, 46, 6, "#20343b"),
            ],
            "electronics circuit science",
            collections["circuits"]["url"] + "/svgFiles/" + path.name,
        )

    github(
        "workshop", "brett-labels", "Workshop SVG Labels", "Brett Tolbert", "CC0 1.0"
    )
    # Use the O-ring and socket-wrench designs; omit sheets containing third-party logos.
    data = (SRC / "brett-labels/O-Rings/o-rings.svg").read_bytes()
    asset = store_svg(
        "workshop-orings",
        cropped(data, (0, 0, 1024, 500), True),
        "workshop",
        "Replacement O-rings",
    )
    w = 82
    h = w * 500 / 1024

    def pos(px: float, py: float) -> tuple[float, float]:
        return ((px / 1024 - 0.5) * w, (py / 500 - 0.5) * h)

    objects = [picture(asset, 0, 0, w, h)]
    for name, value, px, py, pw, ph, fill in [
        ("Heading", "REPLACEMENT SEALS", 452, 128, 480, 28, "#000000"),
        ("Title", "O-RINGS", 448, 222, 480, 78, "#000000"),
        ("Use", "FOR GAS CANS", 478, 341, 440, 40, "#ffffff"),
        ("Detail", "A SIMPLE SEAL FOR YOUR GAS CAN", 452, 423, 480, 20, "#000000"),
    ]:
        cx, cy = pos(px + pw / 2, py)
        objects.append(
            text(name, value, cx, cy, pw / 1024 * w, ph / 1024 * w, fill, align="left")
        )
    add(
        "workshop",
        "o-rings",
        "Replacement O-rings",
        "Organization",
        objects,
        "workshop tools",
        collections["workshop"]["url"] + "/O-Rings",
    )

    data = (SRC / "brett-labels/SocketWrenches/SocketWrenches.svg").read_bytes()
    asset = store_svg(
        "workshop-sockets",
        cropped(data, (0, 24, 1008, 192), True),
        "workshop",
        "Socket wrenches",
    )
    add(
        "workshop",
        "socket-wrenches",
        "Socket wrenches",
        "Organization",
        [
            picture(asset, 0, 0, 84, 16),
            text("Title", "Socket Wrenches", 16.5, -2.2, 30, 4.2, "#000000"),
            text(
                "Detail", "Wrenches and accessories", 16.5, 2.5, 30, 3, "#000000", False
            ),
        ],
        "workshop tools",
    )

    github(
        "blabel",
        "blabel",
        "blabel",
        "Edinburgh Genome Foundry, University of Edinburgh",
        "MIT",
        license_file="LICENCE.txt",
    )
    bar, _ = barcode_asset("SAMPLE-001", "blabel")
    add(
        "blabel",
        "sample",
        "Laboratory sample label",
        "Education",
        [
            rect(0, 0, 80, 48, "#ffffff", stroke="#333333", strokeWidth=0.4),
            text("Heading", "Sample collection", 0, -17, 68, 7),
            picture(bar, 0, -3, 66, 15, "Barcode", stretch=True),
            text("Sample ID", "SAMPLE-001", 0, 10, 60, 5, font="Courier New"),
            text("Sample", "Water sample", 0, 18, 60, 5, bold=False),
        ],
        "lab science sample",
        collections["blabel"]["url"] + "/examples/labels_on_a4_paper",
    )
    qr = qr_asset("SAMPLE-002", "blabel")
    add(
        "blabel",
        "qr-date",
        "Sample QR code and date",
        "Education",
        [
            rect(0, 0, 80, 40, "#ffffff", stroke="#333333", strokeWidth=0.4),
            picture(qr, -20, 0, 32, 32, "QR code"),
            text("Sample", "Plant sample", 15, -10, 40, 9),
            text("Note", "Research collection", 15, 1, 40, 5, bold=False),
            text("Date", "{{Date}}", 15, 11, 40, 5, bold=False),
        ],
        "lab science qr",
        collections["blabel"]["url"] + "/examples/qrcode_and_date",
    )
    add(
        "blabel",
        "task",
        "Task label",
        "Planner",
        [
            rect(0, 0, 76, 28, "#e8f4e8", radius=3),
            text("Task", "✓  Check incubator", 0, 0, 64, 10, "#285c35"),
        ],
        "lab task",
        collections["blabel"]["url"] + "/examples/labels_from_spreadsheet",
    )


def main() -> None:
    """Generate the bundled catalog."""
    global SRC
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "sources", type=Path, help="Directory containing downloaded collections"
    )
    args = parser.parse_args()
    SRC = args.sources.resolve()
    data = json.loads((SRC / "niimai.json").read_text())
    values = [
        k["code"]["value"]
        for k in data["KINDS"]
        if k.get("code", {}).get("type") == "code128"
    ]
    prepare_barcodes([*values, "SAMPLE-001"])
    originals()
    niimai()
    pantry()
    thankfinch()
    kenney()
    openclipart()
    additional()
    OUT.mkdir(parents=True, exist_ok=True)
    catalog = {
        "collections": list(collections.values()),
        "templates": templates,
        "assets": assets,
    }
    payload = json.dumps(catalog, ensure_ascii=False, separators=(",", ":")).encode()
    (OUT / "catalog.json.gz").write_bytes(
        gzip.compress(payload, compresslevel=9, mtime=0)
    )
    notices = "\n\n".join("=" * 72 + "\n" + c["notice"] for c in collections.values())
    (OUT / "LICENSES.txt").write_text(notices + "\n", encoding="utf-8")
    counts = Counter(t["collection"] for t in templates)
    for key, count in counts.items():
        sys.stdout.write(f"{collections[key]['name']}: {count}\n")
    sys.stdout.write(
        f"Total: {len(templates)}; compressed bytes: {(OUT / 'catalog.json.gz').stat().st_size}\n"
    )


if __name__ == "__main__":
    main()
