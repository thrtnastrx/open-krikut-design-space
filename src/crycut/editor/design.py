"""Validate additional design settings and process sticker artwork."""

import io
import math
from collections.abc import Iterator
from typing import Any

import numpy as np
from PIL import Image, ImageColor, ImageDraw
from scipy import ndimage

from ..models import JsonObject
from .artwork import color, data_url, number, open_raster, parse_data_url

WARPS = {"arc", "wave", "flag", "bulge", "pinch", "twist", "perspective"}
PATTERNS = {"stripes", "diagonal", "dots", "checker", "grid", "hearts"}
MONOGRAMS = {"circle", "diamond", "square", "stacked", "classic"}


def _identifier(value: Any) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 200


def validate_design(
    obj: JsonObject,
    assets: dict[str, Any],
    masks: dict[str, Any],
    depth: int = 0,
) -> None:
    """Validate optional design properties while accepting older projects."""
    kind = obj.get("type")
    for flag in ("flipX", "flipY"):
        if flag in obj and not isinstance(obj[flag], bool):
            raise ValueError(f"Invalid object setting: {flag}")
    if "groups" in obj:
        groups = obj["groups"]
        if (
            not isinstance(groups, list)
            or len(groups) > 20
            or not all(_identifier(g) for g in groups)
            or len(set(groups)) != len(groups)
        ):
            raise ValueError("Invalid object group")
    if "crop" in obj:
        crop = obj["crop"]
        if kind != "image" or not isinstance(crop, dict):
            raise ValueError("Invalid image crop")
        values = {
            side: number(crop.get(side), "Crop", 0, 0.98)
            for side in ("left", "top", "right", "bottom")
        }
        if (
            values["left"] + values["right"] > 0.981
            or values["top"] + values["bottom"] > 0.981
        ):
            raise ValueError("The crop must leave part of the image visible")
        if "shape" in crop and crop["shape"] not in (
            "rectangle",
            "star",
            "ellipse",
            "heart",
            "triangle",
            "hexagon",
        ):
            raise ValueError("Invalid image crop shape")
    if "warp" in obj:
        warp = obj["warp"]
        if not isinstance(warp, dict) or warp.get("type") not in WARPS:
            raise ValueError("Invalid warp")
        number(warp.get("amount"), "Warp amount", -100, 100)
    if "fillStyle" in obj:
        fill = obj["fillStyle"]
        if kind == "image" or not isinstance(fill, dict):
            raise ValueError("Invalid fill")
        if fill.get("type") == "photo":
            asset = fill.get("asset")
            if not isinstance(asset, str) or asset not in assets:
                raise ValueError("A photo fill refers to missing artwork")
            number(fill.get("scale", 1), "Photo zoom", 0.1, 10)
            number(fill.get("x", 0), "Photo position", -100, 100)
            number(fill.get("y", 0), "Photo position", -100, 100)
        elif fill.get("type") == "pattern":
            if fill.get("pattern") not in PATTERNS:
                raise ValueError("Invalid fill pattern")
            color(fill.get("color"), "Pattern color")
            number(fill.get("scale", 4), "Pattern size", 0.5, 50)
        else:
            raise ValueError("Invalid fill")
    if "curve" in obj:
        if kind != "text":
            raise ValueError("Only text can be curved")
        number(obj["curve"], "Text curve", -360, 360)
    if "letterSpacing" in obj:
        if kind != "text":
            raise ValueError("Only text has letter spacing")
        number(obj["letterSpacing"], "Letter spacing", -20, 100)
    if "monogram" in obj:
        mono = obj["monogram"]
        if kind != "text" or not isinstance(mono, dict):
            raise ValueError("Invalid monogram")
        if mono.get("style") not in MONOGRAMS:
            raise ValueError("Invalid monogram style")
        color(mono.get("accent"), "Monogram color")
        letters = obj.get("text")
        if not isinstance(letters, str) or not 1 <= len(letters.strip()) <= 3:
            raise ValueError("A monogram must contain 1 to 3 letters")
    if "templateRole" in obj and obj["templateRole"] not in ("text", "image"):
        raise ValueError("Invalid template field")
    if "merged" in obj:
        from .artwork import validate_object

        merged = obj["merged"]
        if kind != "image" or not isinstance(merged, dict) or depth >= 10:
            raise ValueError("Invalid merged sticker")
        children = merged.get("objects")
        if not isinstance(children, list) or not 1 <= len(children) <= 200:
            raise ValueError("Invalid merged sticker")
        frame = merged.get("frame")
        if not isinstance(frame, dict):
            raise ValueError("Invalid merged sticker bounds")
        number(frame.get("x"), "Merged position", -1000, 1000)
        number(frame.get("y"), "Merged position", -1000, 1000)
        number(frame.get("w"), "Merged width", 0.001, 2000)
        number(frame.get("h"), "Merged height", 0.001, 2000)
        for child in children:
            if not isinstance(child, dict):
                raise ValueError("Invalid merged object")
            validate_object(child, assets, masks, depth + 1)


def iter_objects(objects: list[JsonObject]) -> Iterator[JsonObject]:
    """Iterate over objects and the editable contents of merged stickers."""
    for obj in objects:
        yield obj
        if isinstance(obj.get("merged"), dict):
            yield from iter_objects(obj["merged"].get("objects", []))


def validate_attribution(asset: JsonObject) -> None:
    """Validate optional image source and license information."""
    if "attribution" not in asset:
        return
    attribution = asset["attribution"]
    if not isinstance(attribution, dict):
        raise ValueError("Invalid image attribution")
    for key, value in attribution.items():
        if key not in ("source", "title", "creator", "license", "licenseUrl", "url"):
            raise ValueError("Invalid image attribution")
        if not isinstance(value, str) or len(value) > 4000:
            raise ValueError("Invalid image attribution")


def png_asset(image: Image.Image) -> JsonObject:
    """Encode a transparent image as an editor asset."""
    output = io.BytesIO()
    image.save(output, format="PNG")
    return {
        "src": data_url("image/png", output.getvalue()),
        "width": image.width,
        "height": image.height,
        "kind": "png",
        "opaque": image.convert("RGBA").getchannel("A").getextrema()[0] == 255,
        "warnings": [],
    }


def _load(body: JsonObject) -> Image.Image:
    mime, data = parse_data_url(body.get("image"), 40 * 1024 * 1024)
    if mime != "image/png":
        raise ValueError("Expected a PNG image")
    image = open_raster(data)
    if image.width * image.height > 16_000_000:
        raise ValueError("Image is too large to process")
    return image


def merge(body: JsonObject) -> JsonObject:
    """Connect separate artwork components into a single sticker silhouette."""
    image = _load(body)
    pixels_per_mm = number(body.get("scale", 12), "Scale", 1, 32)
    bridge = number(body.get("bridge", 3), "Connection width", 1, 20)
    fill_color = color(body.get("color", "#ffffff"), "Connection color")
    connect = body.get("connect", True)
    if not isinstance(connect, bool):
        raise ValueError("Invalid merge setting")
    alpha = np.asarray(image.getchannel("A"))
    mask = alpha >= 128
    if not mask.any():
        raise ValueError("The selected objects contain no visible artwork")
    labels, count = ndimage.label(mask, structure=np.ones((3, 3), dtype=bool))
    if connect and count > 1:
        base = Image.new("RGBA", image.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(base)
        rgba = (*ImageColor.getrgb(fill_color), 255)
        width = max(2, round(bridge * pixels_per_mm))
        # Join components along a minimum spanning tree of nearby pixels.
        connected = labels == 1
        remaining = set(range(2, count + 1))
        slices = ndimage.find_objects(labels)
        # Use a reduced representation for large numbers of components.
        while remaining:
            distance, indices = ndimage.distance_transform_edt(
                ~connected, return_indices=True
            )
            best: tuple[float, int, tuple[int, int]] | None = None
            for label in remaining:
                region = slices[label - 1]
                if region is None:
                    continue
                local = np.where(labels[region] == label, distance[region], np.inf)
                flat = int(np.argmin(local))
                value = float(local.flat[flat])
                if best is None or value < best[0]:
                    y, x = np.unravel_index(flat, local.shape)
                    best = (
                        value,
                        label,
                        (int(y + region[0].start), int(x + region[1].start)),
                    )
            if best is None:
                break
            _, label, (y, x) = best
            ty, tx = int(indices[0, y, x]), int(indices[1, y, x])
            draw.line((x, y, tx, ty), fill=rgba, width=width)
            radius = width / 2
            for cx, cy in ((x, y), (tx, ty)):
                draw.ellipse(
                    (cx - radius, cy - radius, cx + radius, cy + radius), fill=rgba
                )
            connected |= labels == label
            remaining.remove(label)
            del distance, indices
        base.alpha_composite(image)
        image = base
    return {"asset": png_asset(image), "components": int(count)}


def separate_colors(body: JsonObject) -> JsonObject:
    """Split an image into transparent layers of similar colors."""
    image = _load(body)
    count = body.get("colors", 4)
    if isinstance(count, bool) or not isinstance(count, int) or not 2 <= count <= 9:
        raise ValueError("Choose between 2 and 9 colors")
    if max(image.size) > 2000:
        image.thumbnail((2000, 2000), Image.Resampling.LANCZOS)
    data = np.asarray(image).copy()
    visible = data[:, :, 3] > 0
    if not visible.any():
        raise ValueError("The image contains no visible artwork")
    pixels = data[:, :, :3][visible]
    sample = pixels
    if len(sample) > 200000:
        step = math.ceil(len(sample) / 200000)
        sample = sample[::step]
    strip = Image.fromarray(sample.reshape(1, -1, 3))
    quantized = strip.quantize(
        colors=count, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE
    )
    palette_raw = quantized.getpalette() or []
    used = sorted({int(i) for i in np.asarray(quantized).ravel()})
    palette = np.array([palette_raw[i * 3 : i * 3 + 3] for i in used], dtype=np.int32)
    # Assign in chunks to limit memory use.
    assignments = np.empty(len(pixels), dtype=np.int16)
    for start in range(0, len(pixels), 100000):
        chunk = pixels[start : start + 100000].astype(np.int32)
        distances = ((chunk[:, None, :] - palette[None, :, :]) ** 2).sum(axis=2)
        assignments[start : start + len(chunk)] = np.argmin(distances, axis=1)
    order = sorted(
        range(len(palette)),
        key=lambda i: int(np.count_nonzero(assignments == i)),
        reverse=True,
    )
    layers = []
    for index in order:
        chosen = assignments == index
        if not chosen.any():
            continue
        layer = np.zeros_like(data)
        rgb = [int(v) for v in palette[index]]
        layer[:, :, :3] = rgb
        alpha = np.zeros(visible.shape, dtype=np.uint8)
        alpha[visible] = np.where(chosen, data[:, :, 3][visible], 0)
        layer[:, :, 3] = alpha
        layers.append(
            {
                "color": "#{:02x}{:02x}{:02x}".format(*rgb),
                "pixels": int(np.count_nonzero(chosen)),
                "asset": png_asset(Image.fromarray(layer)),
            }
        )
    return {"layers": layers}
