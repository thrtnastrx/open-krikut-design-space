"""Offline tests for background removal masks and tiny cut fragments."""

import base64
import copy
import io
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from crycut.editor import artwork, background
from crycut.geometry import trace_alpha


def png(color=(255, 255, 255, 255), size=(20, 20)):
    output = io.BytesIO()
    Image.new("RGBA", size, color).save(output, "PNG")
    return artwork.data_url("image/png", output.getvalue())


def masked_project():
    return {
        "format": "crycut-editor",
        "version": 1,
        "name": "Masked",
        "background": "#ffffff",
        "border": 0,
        "borderColor": "#ffffff",
        "spacing": 3,
        "margin": 3,
        "assets": {
            "image": {
                "src": png((200, 20, 20, 255)),
                "width": 20,
                "height": 20,
                "kind": "png",
            }
        },
        "masks": {"mask": png()},
        "objects": [
            {
                "id": "one",
                "type": "image",
                "name": "Image",
                "asset": "image",
                "mask": "mask",
                "x": 30,
                "y": 30,
                "w": 20,
                "h": 20,
                "rotation": 0,
                "fill": "#000000",
                "stroke": "#000000",
                "strokeWidth": 0,
                "opacity": 1,
                "radius": 0,
                "hidden": False,
                "locked": False,
                "bold": False,
                "italic": False,
                "removeWhite": False,
            }
        ],
    }


def test_project_preserves_original_and_mask():
    project = masked_project()
    original = copy.deepcopy(project)
    assert artwork.validate_project(project) == original
    del project["objects"][0]["mask"]
    del project["masks"]
    assert artwork.validate_project(project) == project


@pytest.mark.parametrize("problem", ["missing", "invalid", "jpeg", "list", "shape"])
def test_invalid_project_masks_rejected(problem):
    project = masked_project()
    if problem == "missing":
        project["masks"] = {}
    elif problem == "invalid":
        project["masks"]["mask"] = (
            "data:image/png;base64," + base64.b64encode(b"bad").decode()
        )
    elif problem == "jpeg":
        project["masks"]["mask"] = png().replace("image/png", "image/jpeg")
    elif problem == "list":
        project["masks"] = []
    elif problem == "shape":
        project["objects"][0]["type"] = "rect"
    with pytest.raises(ValueError):
        artwork.validate_project(project)


def test_unavailable_automatic_removal_offers_manual_tools(monkeypatch):
    monkeypatch.setattr(background.sys, "platform", "linux")
    assert "manual tools" in background.unavailable_reason()
    with pytest.raises(ValueError, match="manual tools"):
        background.remove_background(png())


@pytest.mark.parametrize("mode", ["success", "empty", "failure", "timeout", "invalid"])
def test_native_background_helper_results(monkeypatch, mode):
    monkeypatch.setattr(background, "unavailable_reason", lambda: None)
    monkeypatch.setattr(background, "_helper", lambda: Path("helper"))

    def run(args, **kwargs):
        if mode == "timeout":
            raise subprocess.TimeoutExpired(args, 1)
        if mode == "failure":
            return subprocess.CompletedProcess(args, -11, b"", b"")
        if mode == "invalid":
            return subprocess.CompletedProcess(args, 0, b"invalid", b"")
        root = Path(args[2])
        if mode == "empty":
            return subprocess.CompletedProcess(
                args, 0, b'{"width":20,"height":20,"count":0,"detected":0}', b""
            )
        mask = np.zeros((20, 20), dtype=np.uint8)
        mask[5:15, 5:15] = 255
        (root / "mask-0.raw").write_bytes(mask.tobytes())
        return subprocess.CompletedProcess(
            args, 0, b'{"width":20,"height":20,"count":1,"detected":1}', b""
        )

    monkeypatch.setattr(background.subprocess, "run", run)
    if mode != "success":
        with pytest.raises(ValueError, match="manual tools"):
            background.remove_background(png())
        return
    result = background.remove_background(png())
    _, data = artwork.parse_data_url(result["masks"][0])
    alpha = Image.open(io.BytesIO(data)).getchannel("A")
    assert alpha.getpixel((0, 0)) == 0
    assert alpha.getpixel((10, 10)) == 255


def canvas():
    return np.zeros((170 * 24, 96 * 24), dtype=np.uint8)


@pytest.mark.parametrize("offset", [(1, 1), (0, 2), (2, 2), (3, 1)])
def test_zero_border_joins_tiny_fragments(offset):
    mask = canvas()
    mask[100:200, 100:200] = 255
    dy, dx = offset
    mask[200 - 1 + dy, 200 - 1 + dx] = 255
    assert len(trace_alpha(mask, 0)) == 1


def test_zero_border_preserves_separate_artwork():
    mask = canvas()
    mask[100:200, 100:200] = 255
    mask[300, 300] = 255  # standalone speck
    mask[100:120, 202:222] = 255  # separate, meaningful shape
    assert len(trace_alpha(mask, 0)) == 3


def test_zero_border_keeps_only_tiny_artwork():
    mask = canvas()
    mask[100, 100] = 255
    assert len(trace_alpha(mask, 0)) == 1
