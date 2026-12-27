"""Offline tests for the local sticker editor server."""

import base64
import io
import json
import threading
import time
import urllib.error
import urllib.request
import zipfile
from contextlib import contextmanager
from unittest.mock import Mock

import pytest
from PIL import Image, ImageDraw

from crycut.configuration import PrinterConfig, save_printer
from crycut.editor import artwork, server


def encoded(data):
    return base64.b64encode(data).decode()


def sheet_image(empty=False):
    image = Image.new("RGBA", (384, 680), (0, 0, 0, 0))
    if not empty:
        ImageDraw.Draw(image).rectangle((40, 40, 160, 160), fill="red")
    output = io.BytesIO()
    image.save(output, "PNG")
    return artwork.data_url("image/png", output.getvalue())


def payload(empty=False):
    return {
        "artwork": sheet_image(empty),
        "settings": {"background": "#ffffff", "border": 1, "borderColor": "#ffffff"},
    }


def project():
    return {
        "format": "crycut-editor",
        "version": 1,
        "name": "My stickers",
        "background": "#ffffff",
        "border": 1,
        "borderColor": "#ffffff",
        "spacing": 3,
        "margin": 3,
        "assets": {},
        "objects": [
            {
                "id": "one",
                "type": "rect",
                "name": "Rectangle",
                "x": 30,
                "y": 30,
                "w": 20,
                "h": 20,
                "rotation": 0,
                "fill": "#ff0000",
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


@pytest.fixture
def editor(tmp_path):
    config = tmp_path / "printer.json"
    save_printer(config, PrinterConfig("AA:BB:CC:DD:EE:FF", "Test printer", 36))
    instance = server.Editor(tmp_path / "data", config)
    http = server.EditorServer(0, instance)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    instance.url = f"http://127.0.0.1:{http.server_address[1]}"
    try:
        yield instance
    finally:
        http.shutdown()
        http.server_close()
        thread.join(timeout=5)


def request(editor, path, body=None, headers=None):
    values = {"X-Crycut-Token": editor.token}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        values["Content-Type"] = "application/json"
    values.update(headers or {})
    req = urllib.request.Request(editor.url + path, data=data, headers=values)
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            content = response.read()
            if response.headers.get_content_type() == "application/json":
                return response.status, json.loads(content)
            return response.status, content
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def wait_job(editor):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        job = editor.job_status()["job"]
        if job and not job["active"]:
            return job
        time.sleep(0.02)
    raise AssertionError("Job did not finish")


def test_static_files_and_request_protection(editor):
    status, page = request(editor, "/")
    assert status == 200 and editor.token.encode() in page
    assert request(editor, "/editor.js")[0] == 200
    assert b"/layers.js" in page
    assert request(editor, "/layers.js")[0] == 200
    assert b"/tabs.js" in page
    assert request(editor, "/tabs.js")[0] == 200
    assert request(editor, "/editor.css")[0] == 200
    assert request(editor, "/../pyproject.toml")[0] == 404
    assert (
        request(editor, "/api/projects", headers={"X-Crycut-Token": "wrong"})[0] == 403
    )
    assert request(editor, "/", headers={"Host": "example.com"})[0] == 403
    assert (
        request(
            editor,
            "/api/print/start",
            {},
            headers={"Origin": "http://example.com"},
        )[0]
        == 403
    )


@pytest.mark.parametrize("fmt,name", [("PNG", "a.png"), ("JPEG", "a.jpg")])
def test_import_raster(editor, fmt, name):
    output = io.BytesIO()
    Image.new("RGB", (20, 10), "blue").save(output, fmt)
    status, result = request(
        editor, "/api/import", {"name": name, "data": encoded(output.getvalue())}
    )
    assert status == 200
    assert (result["width"], result["height"]) == (20, 10)
    assert result["opaque"] is True
    assert result["src"].startswith("data:image/png;base64,")


def test_import_svg_removes_active_and_external_content(editor):
    svg = b"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 10" onload="alert(1)">
    <script>alert(1)</script><foreignObject/><image href="https://example.com/a.png"/>
    <rect width="20" height="10" fill="red"/></svg>"""
    status, result = request(
        editor, "/api/import", {"name": "a.svg", "data": encoded(svg)}
    )
    assert status == 200
    _, clean = artwork.parse_data_url(result["src"])
    assert b"<script" not in clean and b"example.com" not in clean
    assert b"onload" not in clean and b"<rect" in clean
    assert result["warnings"]


@pytest.mark.parametrize(
    "name,data",
    [
        ("a.txt", b"hello"),
        ("a.png", b"broken"),
        ("a.svg", b"<svg"),
        ("a.png", b""),
        ("a.svg", b'<!DOCTYPE svg [<!ENTITY x "bad">]><svg>&x;</svg>'),
    ],
)
def test_invalid_imports(editor, name, data):
    status, result = request(
        editor, "/api/import", {"name": name, "data": encoded(data)}
    )
    assert status == 400 and result["error"]


def test_save_open_and_delete_project(editor):
    assert request(editor, "/api/projects") == (200, {"projects": []})
    doc = project()
    assert request(editor, "/api/projects/save", {"project": doc})[0] == 200
    assert request(editor, "/api/projects/save", {"project": doc})[0] == 409
    assert (
        request(editor, "/api/projects/save", {"project": doc, "overwrite": True})[0]
        == 200
    )
    assert request(editor, "/api/projects/open", {"name": doc["name"]}) == (
        200,
        {"project": doc},
    )
    assert request(editor, "/api/projects")[1]["projects"][0]["name"] == doc["name"]
    assert request(editor, "/api/projects/delete", {"name": doc["name"]})[0] == 200
    assert request(editor, "/api/projects/open", {"name": doc["name"]})[0] == 400
    invalid = project()
    invalid["objects"][0]["w"] = -1
    assert request(editor, "/api/projects/validate", {"project": invalid})[0] == 400


def test_preview_and_exports(editor):
    status, preview = request(editor, "/api/preview", payload())
    assert status == 200 and preview["cuts"] == 1
    xs = [p[0] for p in preview["paths"][0]]
    ys = [p[1] for p in preview["paths"][0]]
    assert min(xs) == pytest.approx(9, abs=0.3)
    assert min(ys) == pytest.approx(9, abs=0.3)
    assert max(xs) == pytest.approx(41, abs=0.3)
    assert max(ys) == pytest.approx(41, abs=0.3)
    status, bundle = request(
        editor, "/api/export", {**payload(), "kind": "zip", "project": project()}
    )
    assert status == 200
    with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
        assert set(archive.namelist()) == {
            "design.png",
            "sheet-print.jpg",
            "sheet-cut.plt",
            "preview.png",
            "export.json",
            "project.crycut.json",
        }
    for kind, prefix in [
        ("png", b"\x89PNG"),
        ("jpg", b"\xff\xd8"),
        ("plt", b"IN "),
        ("pdf", b"%PDF"),
    ]:
        status, content = request(editor, "/api/export", {**payload(), "kind": kind})
        assert status == 200 and content.startswith(prefix)
    assert request(editor, "/api/export", {**payload(), "kind": "bad"})[0] == 400
    assert request(editor, "/api/preview", payload(empty=True))[0] == 400


@pytest.fixture
def fake_printer(monkeypatch):
    client = Mock()
    client.events = []

    @contextmanager
    def connect(address):
        yield client, 2

    monkeypatch.setattr(server, "connect", connect)
    submit = Mock()

    def complete(client, sheet, emit, **kwargs):
        emit("submitting", copies=kwargs["copies"])
        emit("accepted", job_id=7)
        emit("upload", sent=1, total=1)
        emit("uploaded")
        emit(
            "progress",
            stage="Cutting",
            substate=3030,
            cutting_progress=1,
            cut_contours=1,
            estimated_sheet_seconds=10,
            estimated_remaining_seconds=2,
            alerts_raw=":0:0",
        )
        return {"job-state": 9}

    submit.side_effect = complete
    monkeypatch.setattr(server, "submit", submit)
    return submit


def test_print_requires_confirmation_and_is_sent_once(editor, fake_printer):
    status, prepared = request(editor, "/api/print/prepare", {**payload(), "copies": 2})
    assert status == 200
    fake_printer.assert_not_called()
    token = prepared["token"]
    assert request(editor, "/api/print/start", {"token": token})[0] == 400
    fake_printer.assert_not_called()
    assert (
        request(editor, "/api/print/start", {"token": token, "confirmed": True})[0]
        == 200
    )
    job = wait_job(editor)
    assert job["state"] == "completed" and job["printer_job"] == 7
    assert fake_printer.call_count == 1
    assert fake_printer.call_args.kwargs["copies"] == 2
    assert (
        request(editor, "/api/print/start", {"token": token, "confirmed": True})[0]
        == 409
    )
    assert fake_printer.call_count == 1


def test_print_failure_is_not_retried(editor, fake_printer):
    def fail(client, sheet, emit, **kwargs):
        emit("submitting")
        raise ConnectionError("Connection lost")

    fake_printer.side_effect = fail
    prepared = editor.prepare(payload())
    editor.start_print({"token": prepared["token"], "confirmed": True})
    job = wait_job(editor)
    assert job["state"] == "failed"
    assert "Connection lost" in job["message"]
    assert "Check the printer" in job["message"]
    assert fake_printer.call_count == 1


def test_disabled_printing_and_invalid_copies(editor, fake_printer):
    editor.allow_printing = False
    assert request(editor, "/api/print/prepare", payload())[0] == 400
    assert request(editor, "/api/print/prepare", {**payload(), "copies": 0})[0] == 400
    fake_printer.assert_not_called()


def test_printer_status_and_discovery(editor, fake_printer, monkeypatch):
    from crycut.discovery import DiscoveredPrinter

    monkeypatch.setattr(server, "read_status", Mock(return_value={"state": "Idle"}))
    monkeypatch.setattr(server, "structured_status", lambda value: value)
    assert request(editor, "/api/printer")[1]["name"] == "Test printer"
    assert request(editor, "/api/printer/status", {})[0] == 200
    monkeypatch.setattr(
        server,
        "discover_printers",
        Mock(return_value=[DiscoveredPrinter("11:22:33:44:55:66", "Other printer")]),
    )
    assert request(editor, "/api/printer/discover", {})[1]["printers"][0]["name"] == (
        "Other printer"
    )
    assert (
        request(editor, "/api/printer/select", {"address": "11:22:33:44:55:66"})[1][
            "name"
        ]
        == "Other printer"
    )
    assert request(editor, "/api/printer/select", {"address": "unknown"})[0] == 400
    with editor.device():
        assert request(editor, "/api/printer/status", {})[0] == 409
    editor.printer_config.unlink()
    assert request(editor, "/api/printer")[1]["configured"] is False
