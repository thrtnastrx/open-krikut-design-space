"""Tests for sticker design, templates, image repositories, and settings."""

import copy
import json
import zipfile
from collections import Counter

import numpy as np
import pytest
from PIL import Image, ImageDraw
from scipy import ndimage
from test_editor import editor, project, request  # noqa: F401

from crycut.editor import artwork, design, free_images, image_repositories, settings
from crycut.geometry import trace_alpha, trace_with_holes


def png(image):
    return design.png_asset(image)["src"]


def two_shapes():
    image = Image.new("RGBA", (120, 60), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rectangle((10, 10, 35, 45), fill="red")
    draw.rectangle((85, 10, 110, 45), fill="blue")
    return image


def components(asset):
    _, data = artwork.parse_data_url(asset["src"])
    alpha = np.asarray(artwork.open_raster(data).getchannel("A"))
    return ndimage.label(alpha >= 128)[1]


def test_merge_connects_separate_objects():
    image = png(two_shapes())
    connected = design.merge({"image": image, "scale": 4, "bridge": 3})
    separate = design.merge({"image": image, "scale": 4, "connect": False})
    assert components(connected["asset"]) == 1
    assert components(separate["asset"]) == 2
    with pytest.raises(ValueError):
        design.merge({"image": png(Image.new("RGBA", (10, 10)))})


def test_color_separation_preserves_transparency():
    result = design.separate_colors({"image": png(two_shapes()), "colors": 2})
    assert {layer["color"] for layer in result["layers"]} == {"#ff0000", "#0000ff"}
    assert sum(layer["pixels"] for layer in result["layers"]) == 26 * 36 * 2
    for layer in result["layers"]:
        _, data = artwork.parse_data_url(layer["asset"]["src"])
        assert artwork.open_raster(data).getpixel((0, 0))[3] == 0
    with pytest.raises(ValueError):
        design.separate_colors({"image": png(two_shapes()), "colors": 10})


def test_optional_interior_cuts():
    image = Image.new("L", (96 * 24, 170 * 24), 0)
    draw = ImageDraw.Draw(image)
    draw.ellipse((100, 100, 860, 860), fill=255)
    draw.ellipse((300, 300, 660, 660), fill=0)
    assert len(trace_alpha(image, 1)) == 1
    paths = trace_with_holes(image, 1)
    assert len(paths) == 2
    inner_width = max(x for x, _ in paths[0]) - min(x for x, _ in paths[0])
    outer_width = max(x for x, _ in paths[1]) - min(x for x, _ in paths[1])
    assert inner_width < outer_width


@pytest.mark.parametrize(
    "changes",
    [
        {"groups": ["a", "a"]},
        {"groups": "a"},
        {"flipX": "yes"},
        {"crop": {"left": 0, "top": 0, "right": 0, "bottom": 0}},
        {"warp": {"type": "unknown", "amount": 10}},
        {"warp": {"type": "arc", "amount": 101}},
        {"fillStyle": {"type": "photo", "asset": "missing"}},
        {"fillStyle": {"type": "pattern", "pattern": "unknown", "color": "#ffffff"}},
        {"fillStyle": {"type": "unknown"}},
        {"curve": 20},
        {"letterSpacing": 2},
        {"monogram": {"style": "circle", "accent": "#ffffff"}},
        {"templateRole": "unknown"},
        {"merged": {"objects": []}},
    ],
)
def test_invalid_design_properties(changes):
    value = project()
    value["objects"][0].update(changes)
    with pytest.raises(ValueError):
        artwork.validate_project(value)


def test_templates_and_merged_projects(editor):  # noqa: F811
    value = project()
    child = copy.deepcopy(value["objects"][0])
    child["fillStyle"] = {
        "type": "pattern",
        "pattern": "dots",
        "color": "#ffffff",
        "scale": 3,
    }
    value["assets"]["image"] = design.png_asset(two_shapes())
    value["assets"]["image"]["attribution"] = {"source": "Test", "license": "CC0-1.0"}
    merged = copy.deepcopy(child)
    merged.pop("fillStyle")
    merged.update(
        type="image",
        asset="image",
        crop={"left": 0.1, "top": 0, "right": 0, "bottom": 0},
        merged={"objects": [child], "frame": {"x": 30, "y": 30, "w": 20, "h": 20}},
    )
    value["objects"] = [merged]
    assert request(editor, "/api/templates/save", {"project": value})[0] == 200
    assert request(editor, "/api/templates/save", {"project": value})[0] == 409
    assert request(editor, "/api/templates")[1]["templates"] == [
        {"name": value["name"], "objects": 1}
    ]
    status, opened = request(editor, "/api/templates/open", {"name": value["name"]})
    assert status == 200
    assert opened["project"]["objects"][0]["merged"]["objects"][0] == child
    assert (
        request(editor, "/api/templates/save", {"project": value, "overwrite": True})[0]
        == 200
    )
    assert request(editor, "/api/templates/delete", {"name": value["name"]})[0] == 200
    assert request(editor, "/api/templates/open", {"name": value["name"]})[0] == 400

    value["assets"]["image"]["attribution"] = {"unexpected": "value"}
    with pytest.raises(ValueError):
        artwork.validate_project(value)


def test_bundled_images_include_attribution_and_licenses(editor):  # noqa: F811
    catalog = free_images.catalog()
    assert {item["source"] for item in catalog["items"]} == {
        "Microsoft Fluent Emoji",
        "Google Noto Emoji",
        "Tabler Icons",
        "Openclipart",
    }
    counts = Counter(item["source"] for item in catalog["items"])
    assert counts["Microsoft Fluent Emoji"] >= 1000
    assert counts["Google Noto Emoji"] >= 1000
    assert counts["Tabler Icons"] >= 4000
    assert counts["Openclipart"] >= 200
    assert len({item["id"] for item in catalog["items"]}) == len(catalog["items"])
    bundled = free_images._catalog()
    with zipfile.ZipFile(free_images._ROOT / "library.zip") as archive:
        files = set(archive.namelist())
    sampled = Counter()
    for item in catalog["items"]:
        assert bundled["files"][item["id"]] in files
        assert bundled["thumbnails"][item["id"]] in files
        assert item["attribution"]["license"]
        assert item["attribution"]["url"].startswith("https://")
        if sampled[item["source"]] < 5:
            sampled[item["source"]] += 1
            asset = free_images.get_image({"id": item["id"]})
            assert asset["kind"] == "svg"
            assert asset["attribution"] == item["attribution"]

    first = request(editor, "/api/images/browse", {"page": 0})[1]
    second = request(editor, "/api/images/browse", {"page": 1})[1]
    assert first["total"] == len(catalog["items"])
    assert len(first["items"]) == len(second["items"]) == 24
    assert not (
        {item["id"] for item in first["items"]}
        & {item["id"] for item in second["items"]}
    )
    assert all(item["thumbnail"].startswith("data:image/") for item in first["items"])
    last = request(editor, "/api/images/browse", {"page": first["pages"] - 1})[1]
    assert last["page"] == first["pages"] - 1
    assert last["items"]
    status, result = request(editor, "/api/images/licenses")
    assert status == 200 and len(result["licenses"]) == 4
    status, result = request(editor, "/api/images/browse", {"query": "cat"})
    assert status == 200 and result["total"] > 0
    status, result = request(
        editor,
        "/api/images/get",
        {"repository": "builtin-fluent", "id": "fluent-cat-face"},
    )
    assert status == 200 and result["asset"]["name"] == "Cat face"
    assert (
        request(
            editor,
            "/api/images/get",
            {"repository": "builtin-noto", "id": "fluent-cat-face"},
        )[0]
        == 400
    )


def test_settings_persist_and_control_repositories(editor, tmp_path):  # noqa: F811
    folder = tmp_path / "images"
    folder.mkdir()
    two_shapes().save(folder / "colors.png")
    (folder / "icon.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
        '<rect width="10" height="10" fill="currentColor"/><script>alert(1)</script></svg>'
    )
    (folder / "broken.png").write_bytes(b"not an image")
    outside = tmp_path / "outside.png"
    two_shapes().save(outside)
    (folder / "outside.png").symlink_to(outside)

    status, initial = request(editor, "/api/settings")
    assert status == 200 and len(initial["settings"]["imageRepositories"]) == 6
    status, added = request(
        editor,
        "/api/settings",
        {
            "action": "add",
            "repository": {
                "type": "folder",
                "name": "Local",
                "location": str(folder),
                "license": "CC0-1.0",
            },
        },
    )
    assert status == 200
    repo = added["settings"]["imageRepositories"][-1]
    status, result = request(editor, "/api/images/browse", {"repository": repo["id"]})
    assert status == 200
    assert {item["name"] for item in result["items"]} == {"colors", "icon"}
    assert result["warnings"]
    for item in result["items"]:
        status, loaded = request(
            editor, "/api/images/get", {"repository": repo["id"], "id": item["id"]}
        )
        assert status == 200
        assert loaded["asset"]["attribution"]["license"] == "CC0-1.0"

    saved_path = editor.storage / "settings.json"
    saved = json.loads(saved_path.read_text())
    saved["futureSetting"] = {"value": 3}
    saved_path.write_text(json.dumps(saved))
    assert (
        request(
            editor, "/api/settings", {"action": "set", "settings": {"snapToGrid": True}}
        )[0]
        == 200
    )
    for identifier in (repo["id"], "builtin-wikimedia"):
        assert (
            request(editor, "/api/settings", {"action": "remove", "id": identifier})[0]
            == 200
        )

    persisted = settings.load(editor.storage)
    assert persisted["snapToGrid"] is True
    assert persisted["futureSetting"] == {"value": 3}
    assert request(editor, "/api/images/browse", {"repository": repo["id"]})[0] == 400
    assert (
        request(
            editor,
            "/api/images/browse",
            {"repository": "builtin-wikimedia", "query": "cat"},
        )[0]
        == 400
    )
    assert (
        request(
            editor, "/api/settings", {"action": "restore", "id": "builtin-wikimedia"}
        )[0]
        == 200
    )
    assert (folder / "colors.png").exists()


@pytest.mark.parametrize(
    "repository",
    [
        {"type": "folder", "name": "Missing", "location": "/missing/image/folder"},
        {"type": "folder", "name": "Relative", "location": "images"},
        {"type": "github", "name": "Bad", "location": "https://example.com/a/b"},
        {"type": "github", "name": "Bad", "location": "https://github.com/a"},
        {"type": "catalog", "name": "Bad", "location": "http://example.com/a.json"},
        {
            "type": "catalog",
            "name": "Bad",
            "location": "https://user:pass@example.com/a",
        },
        {"type": "unknown", "name": "Bad", "location": "x"},
    ],
)
def test_invalid_repositories(tmp_path, repository):
    with pytest.raises(ValueError):
        settings.update(tmp_path, {"action": "add", "repository": repository})


def test_corrupt_settings_are_preserved(editor):  # noqa: F811
    editor.storage.mkdir(parents=True, exist_ok=True)
    path = editor.storage / "settings.json"
    path.write_text("broken")
    assert request(editor, "/api/settings")[0] == 400
    assert request(editor, "/api/images/licenses")[0] == 400
    assert (
        request(
            editor,
            "/api/settings",
            {"action": "set", "settings": {"snapToGrid": True}},
        )[0]
        == 400
    )
    assert path.read_text() == "broken"


def test_online_custom_repositories(tmp_path, monkeypatch):
    svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
        b'<circle cx="5" cy="5" r="4"/></svg>'
    )
    calls = []

    def fetch(url, limit=artwork.MAX_IMPORT):
        calls.append(url)
        if url == "https://example.com/art/catalog.json":
            return json.dumps(
                {
                    "license": "CC0-1.0",
                    "images": [
                        {"name": "Circle", "url": "circle.svg", "tags": ["round"]},
                        "circle.svg",
                        {"name": "Invalid", "url": "http://example.com/a.png"},
                    ],
                }
            ).encode()
        if url.startswith("https://api.github.com/"):
            return json.dumps(
                {
                    "tree": [
                        {"type": "blob", "path": "icons/star.svg", "size": len(svg)},
                        {"type": "blob", "path": "other.svg", "size": len(svg)},
                        {"type": "blob", "path": "icons/README.md"},
                    ],
                    "truncated": True,
                }
            ).encode()
        return svg

    monkeypatch.setattr(image_repositories, "_fetch", fetch)
    storage = tmp_path / "data"
    for kind, location in (
        ("catalog", "https://example.com/art/catalog.json"),
        ("github", "https://github.com/owner/repo/tree/main/icons"),
    ):
        value = settings.update(
            storage,
            {
                "action": "add",
                "repository": {"type": kind, "name": kind, "location": location},
            },
        )
        repo = value["imageRepositories"][-1]
        result = image_repositories.browse(storage, {"repository": repo["id"]})
        assert len(result["items"]) == 1
        item = result["items"][0]
        asset = image_repositories.get_image(
            storage, {"repository": repo["id"], "id": item["id"]}
        )
        assert asset["kind"] == "svg"
        assert asset["attribution"]["source"] == kind
    assert "https://raw.githubusercontent.com/owner/repo/main/icons/star.svg" in calls


def test_online_builtin_search_respects_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(
        free_images,
        "search",
        lambda body: {
            "items": [{"id": body["provider"] + "-1", "name": body["query"]}],
            "warnings": [],
        },
    )
    monkeypatch.setattr(free_images, "get_image", lambda body: {"name": body["id"]})
    assert (
        image_repositories.browse(tmp_path, {"repository": "builtin-met"})["items"]
        == []
    )
    result = image_repositories.browse(
        tmp_path, {"repository": "builtin-met", "query": "flower"}
    )
    assert result["items"][0]["repository"] == "builtin-met"
    assert image_repositories.get_image(
        tmp_path, {"repository": "builtin-met", "id": "met-1"}
    ) == {"name": "met-1"}
    with pytest.raises(ValueError):
        image_repositories.get_image(
            tmp_path, {"repository": "builtin-met", "id": "wikimedia-1"}
        )


def test_license_filtering():
    assert (
        free_images._license_kind("https://creativecommons.org/publicdomain/zero/1.0/")
        == "cc0"
    )
    assert (
        free_images._license_kind("https://creativecommons.org/licenses/by-nc/4.0/")
        is None
    )
    with pytest.raises(ValueError):
        free_images._check_url("https://example.com/image.png")


def test_branding_assets(editor):  # noqa: F811
    for path in ("/favicon.svg", "/favicon.png", "/favicon.ico", "/logo.svg"):
        status, content = request(editor, path)
        assert status == 200 and content
    page = request(editor, "/")[1]
    assert b'src="/favicon.svg"' in page
