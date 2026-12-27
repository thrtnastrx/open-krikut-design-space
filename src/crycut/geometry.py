"""Derive closed sticker outlines from a design's alpha, in canvas millimeters."""

import itertools
import math

import contourpy
import numpy as np
from numpy.typing import NDArray
from PIL import Image
from scipy import ndimage

from .models import Contour

TRACE_PX_PER_MM = 24
SIMPLIFY_MM = 0.02


def rectangle_path(x: float, y: float, w: float, h: float) -> Contour:
    """Return a closed rectangular contour in design coordinates."""
    return [(x + w, y + h), (x + w, y), (x, y), (x, y + h), (x + w, y + h)]


def simplify_open(points: NDArray[np.float64], tolerance: float) -> NDArray[np.float64]:
    """Simplify a polyline with Ramer-Douglas-Peucker, preserving endpoints."""
    keep = {0, len(points) - 1}
    stack = [(0, len(points) - 1)]
    while stack:
        start, stop = stack.pop()
        if stop <= start + 1:
            continue
        line = points[stop] - points[start]
        offsets = points[start + 1 : stop] - points[start]
        # Explicit 2D arithmetic avoids BLAS-dependent rounding in equal-distance
        # ties, keeping exported vertices stable across system and uv wheels.
        length2 = line[0] * line[0] + line[1] * line[1]
        if length2:
            projection = offsets[:, 0] * line[0] + offsets[:, 1] * line[1]
            fraction = np.clip(projection / length2, 0, 1)
            distances = np.linalg.norm(offsets - fraction[:, None] * line, axis=1)
        else:
            distances = np.linalg.norm(offsets, axis=1)
        index = int(np.argmax(distances))
        if distances[index] > tolerance:
            middle = start + 1 + index
            keep.add(middle)
            stack.extend([(start, middle), (middle, stop)])
    return points[sorted(keep)]


def _join_small_fragments(
    mask: NDArray[np.bool_], pixels_per_mm: int
) -> NDArray[np.bool_]:
    """Join tiny fragments separated from nearby artwork by rasterization."""
    labels, count = ndimage.label(mask)
    if count < 2:
        return mask
    sizes = np.bincount(labels.ravel())
    max_area = max(1, round(0.007 * pixels_per_mm**2))
    reach = max(1, round(0.125 * pixels_per_mm))
    result = mask
    height, width = mask.shape
    for label, region in enumerate(ndimage.find_objects(labels), 1):
        if region is None or sizes[label] > max_area:
            continue
        ys, xs = region
        y0, y1 = max(0, ys.start - reach), min(height, ys.stop + reach)
        x0, x1 = max(0, xs.start - reach), min(width, xs.stop + reach)
        window = labels[y0:y1, x0:x1]
        fragment = np.argwhere(window == label)
        neighbors = np.argwhere((window != 0) & (sizes[window] > sizes[label]))
        if not len(neighbors):
            continue
        delta = neighbors[None, :, :] - fragment[:, None, :]
        distances = np.max(np.abs(delta), axis=2)
        flat = int(np.argmin(distances))
        i, j = divmod(flat, len(neighbors))
        if distances[i, j] > reach:
            continue
        if result is mask:
            result = mask.copy()
        y, x = (int(v) for v in fragment[i])
        end_y, end_x = (int(v) for v in neighbors[j])
        # Move one axis at a time so the bridge is four-connected.
        while x != end_x:
            x += 1 if end_x > x else -1
            result[y0 + y, x0 + x] = True
        while y != end_y:
            y += 1 if end_y > y else -1
            result[y0 + y, x0 + x] = True
    return result


def trace_alpha(
    alpha: Image.Image | NDArray[np.uint8],
    border_mm: float = 0,
    pixels_per_mm: int = TRACE_PX_PER_MM,
) -> list[Contour]:
    """
    Trace opaque components, expand by border_mm, and omit interior hole cuts.

    Pixel centers are at (index+0.5)/pixels_per_mm. The alpha threshold is 128.
    No specks/components are silently discarded. Expansion can merge neighbors.
    With no border, tiny fragments next to larger artwork are joined to it.
    """
    if not math.isfinite(border_mm) or border_mm < 0:
        raise ValueError("Border must be a finite, nonnegative number of millimeters")
    alpha = np.asarray(alpha)
    expected = (round(170 * pixels_per_mm), round(96 * pixels_per_mm))
    if alpha.ndim != 2 or alpha.shape != expected:
        raise ValueError(f"Expected alpha raster {expected[1]} x {expected[0]}")
    mask = alpha >= 128
    if not mask.any():
        raise ValueError("No visible artwork found on the transparent canvas")
    if mask.all():
        raise ValueError(
            "The whole canvas is opaque; keep the background transparent for automatic cuts"
        )
    # Internal holes are not separate cuts. This also prevents an isolated
    # element inside an enclosing sticker from receiving a redundant cut.
    mask = ndimage.binary_fill_holes(mask)
    if border_mm:
        rows, columns = np.nonzero(mask)
        bounds = (
            columns.min() / pixels_per_mm,
            rows.min() / pixels_per_mm,
            (columns.max() + 1) / pixels_per_mm,
            (rows.max() + 1) / pixels_per_mm,
        )
        if (
            bounds[0] < border_mm
            or bounds[1] < border_mm
            or bounds[2] + border_mm > 96
            or bounds[3] + border_mm > 170
        ):
            raise ValueError("Requested border extends beyond the 96 x 170 mm canvas")
        del rows, columns
        distance = ndimage.distance_transform_edt(~mask)
        mask |= distance <= border_mm * pixels_per_mm
        del distance
        mask = ndimage.binary_fill_holes(mask)
    if not border_mm:
        joined = _join_small_fragments(mask, pixels_per_mm)
        if joined is not mask:
            mask = ndimage.binary_fill_holes(joined)
    labels, _count = ndimage.label(mask)  # four-connected components
    paths = []
    for label, region in enumerate(ndimage.find_objects(labels), 1):
        if region is None:
            continue
        ys, xs = region
        component = labels[region] == label
        if component.all():
            # Preserve exact straight rectangle edges instead of introducing
            # the half-pixel corner chamfers of marching squares.
            path = rectangle_path(
                xs.start / pixels_per_mm,
                ys.start / pixels_per_mm,
                (xs.stop - xs.start) / pixels_per_mm,
                (ys.stop - ys.start) / pixels_per_mm,
            )
        else:
            contours = contourpy.contour_generator(
                z=np.pad(component, 1).astype(float)
            ).lines(0.5)
            if len(contours) != 1:
                raise ValueError(
                    "Ambiguous touching contours; separate the shapes or add a border"
                )
            points = (
                contours[0] + np.array([xs.start - 0.5, ys.start - 0.5])
            ) / pixels_per_mm
            if not np.array_equal(points[0], points[-1]):
                raise ValueError("Detected an open cut contour")
            # Split the ring so simplification never starts with a zero-length chord.
            pivot = int(np.argmax(np.linalg.norm(points - points[0], axis=1)))
            points = np.concatenate(
                (
                    simplify_open(points[: pivot + 1], SIMPLIFY_MM)[:-1],
                    simplify_open(points[pivot:], SIMPLIFY_MM),
                )
            )
            path = [(float(x), float(y)) for x, y in points]
        paths.append(path)
    # Stable reading order by bounding box; no travel optimization is assumed.
    paths.sort(key=lambda p: (min(y for x, y in p), min(x for x, y in p)))
    return paths


def _contour_path(
    points: NDArray[np.float64], x_offset: int, y_offset: int, pixels_per_mm: int
) -> Contour:
    points = (points + np.array([x_offset - 0.5, y_offset - 0.5])) / pixels_per_mm
    if not np.array_equal(points[0], points[-1]):
        raise ValueError("Detected an open cut contour")
    pivot = int(np.argmax(np.linalg.norm(points - points[0], axis=1)))
    points = np.concatenate(
        (
            simplify_open(points[: pivot + 1], SIMPLIFY_MM)[:-1],
            simplify_open(points[pivot:], SIMPLIFY_MM),
        )
    )
    return [(float(x), float(y)) for x, y in points]


def trace_with_holes(
    alpha: Image.Image | NDArray[np.uint8],
    border_mm: float = 0,
    pixels_per_mm: int = TRACE_PX_PER_MM,
    minimum_hole_mm: float = 1.0,
) -> list[Contour]:
    """Trace outer cuts and optional interior holes, cutting inner paths first."""
    outer = trace_alpha(alpha, border_mm, pixels_per_mm)
    mask = np.asarray(alpha) >= 128
    if border_mm:
        distance = ndimage.distance_transform_edt(~mask)
        mask = mask | (distance <= border_mm * pixels_per_mm)
        del distance
    else:
        mask = _join_small_fragments(mask, pixels_per_mm)
    holes = ndimage.binary_fill_holes(mask) & ~mask
    labels, _ = ndimage.label(holes)
    inner: list[Contour] = []
    minimum = minimum_hole_mm * pixels_per_mm
    for label, region in enumerate(ndimage.find_objects(labels), 1):
        if region is None:
            continue
        ys, xs = region
        component = labels[region] == label
        # Ignore holes too small for a useful cut.
        if (
            min(component.shape) < minimum
            or int(component.sum()) < minimum * minimum * 0.5
        ):
            continue
        contours = contourpy.contour_generator(
            z=np.pad(component, 1).astype(float)
        ).lines(0.5)
        for contour in contours:
            path = _contour_path(
                np.asarray(contour, dtype=np.float64), xs.start, ys.start, pixels_per_mm
            )
            if len(path) >= 4:
                inner.append(path)
    inner.sort(key=lambda p: (min(y for x, y in p), min(x for x, y in p)))
    return inner + outer


def point_in_contour(point: tuple[float, float], path: Contour) -> bool:
    """Return whether a point lies inside a closed contour."""
    x, y = point
    inside = False
    for (x1, y1), (x2, y2) in itertools.pairwise(path):
        if (y1 > y) != (y2 > y):
            crossing = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < crossing:
                inside = not inside
    return inside


def nested_border_order(paths: list[Contour]) -> list[tuple[Contour, bool]]:
    """Order nested contours from outside to inside and identify holes."""
    result: list[tuple[int, Contour]] = []
    boxes = [
        (
            min(x for x, _ in p),
            min(y for _, y in p),
            max(x for x, _ in p),
            max(y for _, y in p),
        )
        for p in paths
    ]
    for i, path in enumerate(paths):
        depth = 0
        # Use a point on the contour; nested contours do not intersect.
        point = path[0]
        for j, other in enumerate(paths):
            if i == j:
                continue
            b = boxes[j]
            if (
                b[0] <= point[0] <= b[2]
                and b[1] <= point[1] <= b[3]
                and point_in_contour(point, other)
            ):
                depth += 1
        result.append((depth, path))
    result.sort(key=lambda item: item[0])
    return [(path, depth % 2 == 1) for depth, path in result]
