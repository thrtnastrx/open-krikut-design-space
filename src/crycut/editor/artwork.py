"""Import artwork and validate self-contained editor projects."""

import base64
import binascii
import io
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from defusedxml import ElementTree as SafeET
from defusedxml.common import DefusedXmlException
from PIL import Image, ImageOps, UnidentifiedImageError

from ..models import JsonObject

MAX_IMPORT = 15 * 1024 * 1024
MAX_PIXELS = 40_000_000
SVG = "http://www.w3.org/2000/svg"
XLINK = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG)
ET.register_namespace("xlink", XLINK)

SVG_ELEMENTS = {
    "svg",
    "g",
    "defs",
    "path",
    "rect",
    "circle",
    "ellipse",
    "line",
    "polyline",
    "polygon",
    "text",
    "tspan",
    "textPath",
    "title",
    "desc",
    "linearGradient",
    "radialGradient",
    "stop",
    "clipPath",
    "mask",
    "use",
    "symbol",
    "pattern",
    "style",
    "filter",
    "feBlend",
    "feColorMatrix",
    "feComponentTransfer",
    "feComposite",
    "feDropShadow",
    "feFlood",
    "feGaussianBlur",
    "feMerge",
    "feMergeNode",
    "feOffset",
    "feFuncA",
    "feFuncR",
    "feFuncG",
    "feFuncB",
    "feMorphology",
    "marker",
    "image",
}
TYPES = {"rect", "ellipse", "triangle", "star", "heart", "polygon", "text", "image"}


def decode(value: Any, limit: int = MAX_IMPORT) -> bytes:
    """Decode base64 data with a size limit."""
    if not isinstance(value, str):
        raise ValueError("Missing file data")
    if len(value) > (limit * 4 // 3) + 8:
        raise ValueError("File is too large")
    try:
        data = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValueError("Invalid file data") from error
    if not data:
        raise ValueError("The file is empty")
    if len(data) > limit:
        raise ValueError("File is too large")
    return data


def data_url(mime: str, data: bytes) -> str:
    """Encode bytes as a data URL."""
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def parse_data_url(value: Any, limit: int = MAX_IMPORT) -> tuple[str, bytes]:
    """Read a supported embedded image."""
    if not isinstance(value, str):
        raise ValueError("Invalid embedded image")
    match = re.fullmatch(
        r"data:(image/png|image/jpeg|image/svg\+xml);base64,(.*)", value, re.DOTALL
    )
    if not match:
        raise ValueError("Invalid embedded image")
    return match[1], decode(match[2], limit)


def _local(name: str) -> str:
    return name.rsplit("}", 1)[-1]


def _safe_css(value: str) -> bool:
    # Escapes can disguise external URLs, so reject them in CSS.
    if "\\" in value or "@import" in value.lower() or "expression" in value.lower():
        return False
    for match in re.finditer(r"url\s*\((.*?)\)", value, re.IGNORECASE | re.DOTALL):
        target = match[1].strip().strip("\"'").strip()
        if not target.startswith("#"):
            return False
    return len(re.findall(r"url\s*\(", value, re.IGNORECASE)) == len(
        re.findall(r"url\s*\((.*?)\)", value, re.IGNORECASE | re.DOTALL)
    )


def _length(value: str | None) -> float | None:
    if not value:
        return None
    match = re.fullmatch(
        r"\s*([+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(px|mm|cm|in|pt|pc)?\s*",
        value,
    )
    if not match:
        return None
    factors = {
        None: 1,
        "px": 1,
        "mm": 96 / 25.4,
        "cm": 96 / 2.54,
        "in": 96,
        "pt": 96 / 72,
        "pc": 16,
    }
    result = float(match[1]) * factors[match[2]]
    return result if math.isfinite(result) and 0 < result <= 100000 else None


def sanitize_svg(data: bytes) -> tuple[bytes, float, float, list[str]]:
    """Remove active content and external resources from an SVG."""
    try:
        root = SafeET.fromstring(data)
    except (ET.ParseError, DefusedXmlException, ValueError) as error:
        raise ValueError(f"Invalid SVG: {error}") from error
    if root.tag not in (f"{{{SVG}}}svg", "svg"):
        raise ValueError("The file is not an SVG image")
    removed = False

    def clean(parent: ET.Element) -> None:
        nonlocal removed
        for child in list(parent):
            namespace = child.tag[1:].split("}")[0] if child.tag.startswith("{") else ""
            if _local(child.tag) not in SVG_ELEMENTS or namespace not in ("", SVG):
                parent.remove(child)
                removed = True
                continue
            clean(child)
        parent.tag = f"{{{SVG}}}{_local(parent.tag)}"
        for key, value in list(parent.attrib.items()):
            local = _local(key).lower()
            drop = local.startswith("on") or not _safe_css(value)
            if local == "href":
                embedded = value.startswith(
                    ("data:image/png;base64,", "data:image/jpeg;base64,")
                )
                if not value.startswith("#") and not (
                    _local(parent.tag) == "image" and embedded
                ):
                    drop = True
            if key.startswith("{") and key.split("}")[0] not in (
                "{" + XLINK,
                "{http://www.w3.org/XML/1998/namespace",
            ):
                drop = True
            if drop:
                del parent.attrib[key]
                removed = True
        if _local(parent.tag) == "style":
            content = "".join(parent.itertext())
            if not _safe_css(content):
                parent.clear()
                parent.tag = f"{{{SVG}}}style"
                removed = True

    clean(root)
    width, height = _length(root.get("width")), _length(root.get("height"))
    view = root.get("viewBox")
    box: list[float] | None = None
    if view:
        try:
            box = [float(v) for v in re.split(r"[\s,]+", view.strip())]
        except ValueError as error:
            raise ValueError("Invalid SVG viewBox") from error
        if (
            len(box) != 4
            or not all(math.isfinite(v) for v in box)
            or box[2] <= 0
            or box[3] <= 0
        ):
            raise ValueError("Invalid SVG viewBox")
    if box:
        if width and not height:
            height = width * box[3] / box[2]
        elif height and not width:
            width = height * box[2] / box[3]
        width = width or box[2]
        height = height or box[3]
    else:
        width, height = width or 300, height or 300
        root.set("viewBox", f"0 0 {width:g} {height:g}")
    root.set("width", f"{width:g}")
    root.set("height", f"{height:g}")
    warnings = (
        ["Unsupported or external SVG content was removed from this image."]
        if removed
        else []
    )
    return ET.tostring(root, encoding="utf-8"), float(width), float(height), warnings


def open_raster(data: bytes) -> Image.Image:
    """Decode a PNG or JPEG and apply its orientation."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in ("PNG", "JPEG"):
                raise ValueError("Use a PNG, JPEG, or SVG file")
            if image.width * image.height > MAX_PIXELS:
                raise ValueError("Image is too large; use an image under 40 megapixels")
            image.load()
            return ImageOps.exif_transpose(image).convert("RGBA")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise ValueError("Cannot read this image") from error


def import_artwork(name: Any, encoded: Any, page: Any = None) -> JsonObject:
    """Validate an imported file and return an embeddable editor asset."""
    if not isinstance(name, str) or not name:
        raise ValueError("Missing file name")
    data = decode(encoded)
    suffix = Path(name).suffix.lower()
    if suffix == ".svg":
        svg, width, height, warnings = sanitize_svg(data)
        return {
            "src": data_url("image/svg+xml", svg),
            "width": width,
            "height": height,
            "kind": "svg",
            "opaque": False,
            "warnings": warnings,
        }
    from . import macos_tools

    if suffix in macos_tools.EXTRA_IMAGES or suffix == ".pdf":
        converted = macos_tools.convert(data, suffix, page)
        if isinstance(converted, dict):
            return {"pdf": True, "pages": converted["pages"]}
        data = converted
    elif suffix not in (".png", ".jpg", ".jpeg"):
        raise ValueError("Use a PNG, JPEG, SVG, HEIC, or PDF file")
    image = open_raster(data)
    output = io.BytesIO()
    image.save(output, format="PNG")
    return {
        "src": data_url("image/png", output.getvalue()),
        "width": image.width,
        "height": image.height,
        "kind": "jpeg" if suffix in (".jpg", ".jpeg") else "png",
        "opaque": image.getchannel("A").getextrema()[0] == 255,
        "warnings": [],
    }


def number(value: Any, label: str, low: float, high: float) -> float:
    """Validate a finite numeric value."""
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not low <= value <= high
    ):
        raise ValueError(f"{label} must be between {low:g} and {high:g}")
    return float(value)


def color(value: Any, label: str) -> str:
    """Validate a hexadecimal color."""
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ValueError(f"{label} must be a color such as #ffffff")
    return value


def project_name(value: Any) -> str:
    """Validate a user-visible project name."""
    if not isinstance(value, str) or not value.strip() or len(value) > 80:
        raise ValueError("Enter a project name of 1 to 80 characters")
    if any(ord(ch) < 32 for ch in value):
        raise ValueError("Project name contains invalid characters")
    return value.strip()


def settings(value: Any) -> JsonObject:
    """Validate sheet rendering settings."""
    if not isinstance(value, dict):
        raise ValueError("Invalid sheet settings")
    result: JsonObject = {
        "background": color(value.get("background"), "Background"),
        "border": number(value.get("border"), "Border", 0, 10),
        "borderColor": color(value.get("borderColor"), "Border color"),
    }
    if "interiorCuts" in value:
        if not isinstance(value["interiorCuts"], bool):
            raise ValueError("Invalid interior cut setting")
        if value["interiorCuts"]:
            result["interiorCuts"] = True
    return result


def validate_object(
    obj: Any, assets: dict[str, Any], masks: dict[str, Any], depth: int = 0
) -> None:
    """Validate one editor object, including nested merged artwork."""
    if not isinstance(obj, dict):
        raise ValueError("Invalid object in project")
    kind = obj.get("type")
    if not isinstance(kind, str) or kind not in TYPES:
        raise ValueError("Unsupported object type")
    if not isinstance(obj.get("name"), str) or len(obj["name"]) > 120:
        raise ValueError("Invalid object name")
    number(obj.get("x"), "Horizontal position", -500, 500)
    number(obj.get("y"), "Vertical position", -500, 500)
    number(obj.get("w"), "Object width", 0.5, 500)
    number(obj.get("h"), "Object height", 0.5, 500)
    number(obj.get("rotation"), "Rotation", -360, 360)
    color(obj.get("fill"), "Fill")
    color(obj.get("stroke"), "Outline color")
    number(obj.get("strokeWidth"), "Outline width", 0, 10)
    number(obj.get("opacity"), "Opacity", 0.05, 1)
    number(obj.get("radius"), "Corner radius", 0, 100)
    for flag in ("hidden", "locked", "bold", "italic", "removeWhite"):
        if not isinstance(obj.get(flag), bool):
            raise ValueError(f"Invalid object setting: {flag}")
    if kind == "image":
        asset_id = obj.get("asset")
        if not isinstance(asset_id, str) or asset_id not in assets:
            raise ValueError("An image object refers to missing artwork")
    if "mask" in obj:
        mask_id = obj["mask"]
        if kind != "image" or not isinstance(mask_id, str) or mask_id not in masks:
            raise ValueError("An object refers to a missing image mask")
    if "effect" in obj:
        from .macos_tools import effect_settings

        effect = obj["effect"]
        if kind != "image" or not isinstance(effect, dict):
            raise ValueError("Invalid image effects")
        effect_settings(effect)
        effect_asset = effect.get("asset")
        if not isinstance(effect_asset, str) or effect_asset not in assets:
            raise ValueError("An image object refers to missing effect artwork")
    if kind == "text":
        text = obj.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 500:
            raise ValueError("Text must contain 1 to 500 characters")
        font = obj.get("font")
        # Keep fonts that are missing on this computer so projects remain portable.
        if (
            not isinstance(font, str)
            or not font.strip()
            or len(font) > 200
            or any(ord(c) < 32 or c in '"\\;{}<>' for c in font)
        ):
            raise ValueError("Unsupported font")
        if obj.get("align") not in ("left", "center", "right"):
            raise ValueError("Invalid text alignment")
    from .design import validate_design

    validate_design(obj, assets, masks, depth)


def validate_project(value: Any) -> JsonObject:
    """Check an editor project before saving or opening it."""
    if (
        not isinstance(value, dict)
        or value.get("format") != "crycut-editor"
        or value.get("version") != 1
    ):
        raise ValueError("This is not a supported Open Krikut Design Space project")
    project_name(value.get("name"))
    settings(value)
    number(value.get("spacing"), "Spacing", 0, 30)
    number(value.get("margin"), "Margin", 0, 30)
    assets, objects = value.get("assets"), value.get("objects")
    if not isinstance(assets, dict) or len(assets) > 400:
        raise ValueError("Invalid project images")
    if not isinstance(objects, list) or len(objects) > 200:
        raise ValueError("A project can contain up to 200 objects")
    for key, asset in assets.items():
        if not isinstance(asset, dict):
            raise ValueError("Invalid project image")
        mime, data = parse_data_url(asset.get("src"), 60 * 1024 * 1024)
        if mime == "image/svg+xml":
            clean, _, _, _ = sanitize_svg(data)
            asset["src"] = data_url(mime, clean)
        else:
            open_raster(data)
        number(asset.get("width"), "Image width", 0.001, 100000)
        number(asset.get("height"), "Image height", 0.001, 100000)
        if not isinstance(key, str):
            raise ValueError("Invalid project image")
    masks = value.get("masks", {})
    if not isinstance(masks, dict) or len(masks) > 200:
        raise ValueError("Invalid project masks")
    for key, mask in masks.items():
        if not isinstance(key, str):
            raise ValueError("Invalid project mask")
        mime, data = parse_data_url(mask, 60 * 1024 * 1024)
        if mime != "image/png":
            raise ValueError("Project masks must be PNG images")
        open_raster(data)
    seen: set[str] = set()
    for obj in objects:
        if not isinstance(obj, dict):
            raise ValueError("Invalid object in project")
        identifier = obj.get("id")
        if not isinstance(identifier, str) or not identifier or identifier in seen:
            raise ValueError("Invalid or duplicate object identifier")
        seen.add(identifier)
        validate_object(obj, assets, masks)
    from .design import validate_attribution

    for asset in assets.values():
        validate_attribution(asset)
    return value
