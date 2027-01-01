"""Tests for the bundled offline template library."""

import math
import tomllib
from pathlib import Path

from test_editor import editor, project, request  # noqa: F401

from crycut.editor import artwork, template_library


def test_bundled_templates_are_valid_and_fit_sheet():
    catalog = template_library.catalog()
    collections = {c["id"]: c for c in catalog["collections"]}
    items = catalog["templates"]
    assert len({t["id"] for t in items}) == len(items)
    assert {"original", "niimai", "pantry", "openclipart", "kenney"} <= set(collections)
    assert {t["collection"] for t in items} == set(collections)
    original_categories = {
        t["category"] for t in items if t["collection"] == "original"
    }
    assert {"Organization", "Products", "Gifts"} <= original_categories

    for start in range(0, len(items), 20):
        ids = [t["id"] for t in items[start : start + 20]]
        result = template_library.get_templates({"ids": ids})
        for t in result["templates"]:
            objects = []
            used = {}
            for i, source in enumerate(t["objects"]):
                obj = {
                    "id": str(i),
                    "name": source["type"],
                    "rotation": 0,
                    "stroke": "#20343b",
                    "strokeWidth": 0,
                    "opacity": 1,
                    "radius": 0,
                    "hidden": False,
                    "locked": False,
                    "bold": False,
                    "italic": False,
                    "removeWhite": False,
                    **source,
                }
                objects.append(obj)
                if obj["type"] == "image":
                    asset = result["assets"][obj["asset"]]
                    used[obj["asset"]] = asset
                    assert (
                        asset["attribution"]["license"]
                        == collections[t["collection"]]["license"]
                    )
            value = project()
            value.update(objects=objects, assets=used)
            artwork.validate_project(value)
            assert any(o["type"] == "text" for o in objects), t["id"]
            xs, ys = [], []
            for o in objects:
                angle = math.radians(o["rotation"])
                w = abs(o["w"] * math.cos(angle)) + abs(o["h"] * math.sin(angle))
                h = abs(o["w"] * math.sin(angle)) + abs(o["h"] * math.cos(angle))
                xs.extend([o["x"] - w / 2, o["x"] + w / 2])
                ys.extend([o["y"] - h / 2, o["y"] + h / 2])
            assert max(xs) - min(xs) <= 96 - 2 * (3 + 1.25), t["id"]
            assert max(ys) - min(ys) <= 170 - 2 * (3 + 1.25), t["id"]


def test_template_library_api_preserves_saved_templates(editor):  # noqa: F811
    saved = project()
    assert request(editor, "/api/templates/save", {"project": saved})[0] == 200
    status, catalog = request(editor, "/api/templates/library")
    assert status == 200
    assert len(catalog["templates"]) > 100

    status, result = request(
        editor, "/api/templates/library/get", {"ids": ["niimai-kitchen-flour"]}
    )
    assert status == 200
    assert result["templates"][0]["name"] == "Flour jar"
    assert result["assets"]

    for ids in ([], "bad", [1], ["missing"], ["x"] * 61):
        assert request(editor, "/api/templates/library/get", {"ids": ids})[0] == 400
    assert (
        request(editor, "/api/templates/library", headers={"X-Crycut-Token": "wrong"})[
            0
        ]
        == 403
    )

    status, licenses = request(editor, "/api/templates/library/licenses")
    assert status == 200
    notices = {entry["source"]: entry for entry in licenses["licenses"]}
    assert set(notices) == {c["name"] for c in catalog["collections"]}
    assert "Copyright (c) 2026 Anam Ahmed" in notices["niimai"]["text"]
    assert "Phosphor Icons" in notices["niimai"]["text"]
    assert "Asdale Dynamics" in notices["Free Pantry Label Kit"]["text"]
    assert all(entry["text"].strip() for entry in notices.values())

    assert request(editor, "/api/templates")[1]["templates"] == [
        {"name": saved["name"], "objects": len(saved["objects"])}
    ]
    assert (
        request(editor, "/api/templates/open", {"name": saved["name"]})[1]["project"]
        == saved
    )


def test_template_library_is_packaged():
    root = Path(__file__).resolve().parents[1]
    config = tomllib.loads((root / "pyproject.toml").read_text())
    assert (
        "editor/template_data/*"
        in config["tool"]["setuptools"]["package-data"]["crycut"]
    )
    data = root / "src" / "crycut" / "editor" / "template_data"
    assert (data / "catalog.json.gz").is_file()
    assert "MIT License" in (data / "LICENSES.txt").read_text()
