"""Tests for the persistent local library of uploaded images."""

import base64
import io
import json

from PIL import Image
from test_editor import editor, project, request  # noqa: F401

from crycut.editor import artwork, photo_library


def image_data(color="red"):
    output = io.BytesIO()
    Image.new("RGB", (40, 30), color).save(output, "PNG")
    return base64.b64encode(output.getvalue()).decode()


def asset(color="red"):
    return artwork.import_artwork("photo.png", image_data(color))


def image_project(name, images):
    value = project()
    value["name"] = name
    value["objects"] = []
    for i, (label, item) in enumerate(images):
        key = f"asset-{i}"
        value["assets"][key] = item
        obj = dict(project()["objects"][0])
        obj.update(id=f"object-{i}", type="image", name=label, asset=key)
        value["objects"].append(obj)
    return value


def browse(editor, **body):
    status, result = request(editor, "/api/photos/browse", body)
    assert status == 200, result
    return result


def test_upload_deduplicate_search_rename_and_remove(editor):  # noqa: F811
    body = {"name": "Beach.png", "data": image_data(), "saveToLibrary": True}
    status, uploaded = request(editor, "/api/import", body)
    assert status == 200
    assert request(editor, "/api/import", {**body, "name": "Copy.png"})[0] == 200
    items = browse(editor)["items"]
    assert [item["name"] for item in items] == ["Beach"]
    assert items[0]["thumbnail"].startswith("data:image/")
    identifier = items[0]["id"]
    assert browse(editor, query="BEACH")["total"] == 1
    assert browse(editor, query="mountain")["total"] == 0

    saved = image_project("Saved", [("Beach", uploaded)])
    assert request(editor, "/api/projects/save", {"project": saved})[0] == 200
    assert (
        request(editor, "/api/photos/rename", {"id": identifier, "name": "Summer"})[0]
        == 200
    )
    assert browse(editor, query="summer")["total"] == 1

    assert request(editor, "/api/photos/remove", {"id": identifier})[0] == 200
    assert browse(editor)["total"] == 0
    status, opened = request(editor, "/api/projects/open", {"name": "Saved"})
    assert status == 200
    assert opened["project"]["assets"]["asset-0"]["src"] == uploaded["src"]
    assert request(editor, "/api/photos/get", {"id": identifier})[0] == 400

    # Automatic migration must respect removal; an explicit upload restores it.
    assert (
        request(editor, "/api/photos/migrate", {"asset": uploaded, "name": "Beach"})[0]
        == 200
    )
    assert browse(editor)["total"] == 0
    assert request(editor, "/api/import", body)[0] == 200
    assert browse(editor)["total"] == 1


def test_migrate_saved_projects_templates_and_mac_drafts(editor):  # noqa: F811
    storage = editor.storage
    (storage / "projects").mkdir(parents=True)
    (storage / "templates").mkdir()
    first = image_project("First", [("Saved photo", asset("red"))])
    second = image_project("Second", [("Template photo", asset("green"))])
    qr = {**asset("black"), "qr": True}
    catalog = {**asset("yellow"), "attribution": {"source": "Catalog"}}
    third = image_project(
        "Third",
        [
            ("Draft photo", asset("blue")),
            ("Duplicate", asset("red")),
            ("QR", qr),
            ("Catalog", catalog),
        ],
    )
    files = {
        editor.project_path("First"): first,
        storage / "templates" / "template.json": second,
        storage / "macos-draft.json": {
            "sessionVersion": 2,
            "project": third,
            "tabs": [{"project": third}],
        },
    }
    for path, value in files.items():
        path.write_text(json.dumps(value))
    before = {path: path.read_bytes() for path in files}
    (storage / "projects" / "broken.json").write_text("not json")

    result = browse(editor)
    assert {item["name"] for item in result["items"]} == {
        "Saved photo",
        "Template photo",
        "Draft photo",
    }
    assert result["warnings"]
    assert all(path.read_bytes() == content for path, content in before.items())
    assert browse(editor, query="third")["items"][0]["name"] == "Draft photo"


def test_deleting_project_keeps_its_photos(editor):  # noqa: F811
    saved = image_project("Saved", [("Keep me", asset())])
    assert request(editor, "/api/projects/save", {"project": saved})[0] == 200
    assert request(editor, "/api/projects/delete", {"name": "Saved"})[0] == 200
    assert [item["name"] for item in browse(editor)["items"]] == ["Keep me"]


def test_photo_library_rejects_invalid_and_unauthorized_requests(editor):  # noqa: F811
    assert (
        request(editor, "/api/photos/browse", {}, headers={"X-Crycut-Token": "wrong"})[
            0
        ]
        == 403
    )
    assert request(editor, "/api/photos/remove", {"id": "../settings"})[0] == 400
    assert (
        request(
            editor, "/api/photos/migrate", {"asset": {"src": "bad"}, "name": "Bad"}
        )[0]
        == 400
    )
    assert browse(editor)["total"] == 0
    svg = artwork.import_artwork(
        "shape.svg",
        base64.b64encode(
            b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><circle r="4"/></svg>'
        ).decode(),
    )
    identifier = photo_library.add(editor.storage, svg, "Shape")
    assert photo_library.get(editor.storage, identifier)["asset"]["kind"] == "svg"


def test_save_edited_photos_as_new_and_replace_library_copy(editor, tmp_path):  # noqa: F811
    original_file = tmp_path / "original.png"
    original_file.write_bytes(base64.b64decode(image_data("red")))
    disk_before = original_file.read_bytes()
    status, uploaded = request(
        editor,
        "/api/import",
        {"name": "Beach.png", "data": image_data("red"), "saveToLibrary": True},
    )
    assert status == 200
    original_id = browse(editor)["items"][0]["id"]
    saved = image_project("Saved", [("Beach", uploaded)])
    assert request(editor, "/api/projects/save", {"project": saved})[0] == 200

    def save(mode, item, source=original_id, edit="crop"):
        return request(
            editor,
            "/api/photos/save-edited",
            {
                "mode": mode,
                "sourceId": source,
                "asset": item,
                "name": "Beach",
                "edit": edit,
            },
        )

    status, result = save("new", asset("green"))
    assert status == 200, result
    assert {i["name"] for i in browse(editor)["items"]} == {"Beach", "Beach (cropped)"}

    status, replaced = save("replace", asset("blue"))
    assert status == 200, replaced
    assert {i["name"] for i in browse(editor)["items"]} == {"Beach", "Beach (cropped)"}
    assert request(editor, "/api/photos/get", {"id": original_id})[0] == 400

    # Subsequent edits of the original project image replace the latest library copy.
    status, second = save("replace", asset("yellow"), edit="background")
    assert status == 200, second
    ids = {i["id"] for i in browse(editor)["items"]}
    assert ids == {result["id"], second["id"]}

    # Resetting can restore an earlier image without creating a replacement loop.
    status, restored = save("replace", uploaded)
    assert status == 200 and restored["id"] == original_id
    status, again = save("replace", asset("blue"))
    assert status == 200, again

    saved["name"] = "Saved again"
    assert request(editor, "/api/projects/save", {"project": saved})[0] == 200
    assert (
        request(editor, "/api/photos/migrate", {"asset": uploaded, "name": "Beach"})[0]
        == 200
    )
    assert {i["id"] for i in browse(editor)["items"]} == {result["id"], again["id"]}
    status, opened = request(editor, "/api/projects/open", {"name": "Saved"})
    assert status == 200
    assert opened["project"]["assets"]["asset-0"]["src"] == uploaded["src"]
    assert original_file.read_bytes() == disk_before

    assert save("replace", {"src": "bad"})[0] == 400
    assert save("invalid", asset("black"))[0] == 400
    assert save("replace", asset("black"), source="../settings")[0] == 400
    assert request(editor, "/api/photos/remove", {"id": again["id"]})[0] == 200
    assert save("replace", asset("black"))[0] == 400
    assert save("new", asset("black"))[0] == 200


def test_edited_photo_setting_persists(editor):  # noqa: F811
    from crycut.editor import settings

    assert settings.load(editor.storage)["editedPhotos"] == "project"
    for mode in ("new", "replace", "project"):
        status, result = request(
            editor,
            "/api/settings",
            {"action": "set", "settings": {"editedPhotos": mode}},
        )
        assert status == 200, result
        assert settings.load(editor.storage)["editedPhotos"] == mode
    status, _ = request(
        editor, "/api/settings", {"action": "set", "settings": {"editedPhotos": "disk"}}
    )
    assert status == 400
