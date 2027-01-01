"""Tests for saving and validating shaped image crops."""

import pytest
from test_editor import editor, request  # noqa: F401
from test_photo_library import asset, image_project

from crycut.editor import artwork


@pytest.mark.parametrize(
    "shape", [None, "star", "ellipse", "heart", "triangle", "hexagon"]
)
def test_crop_shape_save_and_reopen(editor, shape):  # noqa: F811
    value = image_project("Cropped", [("Photo", asset())])
    crop = {"left": 0, "top": 0, "right": 0, "bottom": 0}
    if shape is not None:
        crop["shape"] = shape
    value["objects"][0]["crop"] = crop
    assert request(editor, "/api/projects/save", {"project": value})[0] == 200
    status, opened = request(editor, "/api/projects/open", {"name": "Cropped"})
    assert status == 200
    assert opened["project"] == value


@pytest.mark.parametrize("shape", ["unknown", "", None, [], {}])
def test_invalid_crop_shape(shape):
    value = image_project("Cropped", [("Photo", asset())])
    value["objects"][0]["crop"] = {
        "left": 0,
        "top": 0,
        "right": 0,
        "bottom": 0,
        "shape": shape,
    }
    with pytest.raises(ValueError, match="Invalid image crop shape"):
        artwork.validate_project(value)
