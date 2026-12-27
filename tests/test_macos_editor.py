"""Tests for built-in macOS editor tools and cross-platform projects."""

import base64
import io
import subprocess
import sys
import threading
import urllib.request

import pytest
from PIL import Image, ImageDraw, ImageFont

from crycut import macos_bundle
from crycut.editor import artwork, macos_tools, server

mac = pytest.mark.skipif(sys.platform != "darwin", reason="Requires macOS")


def png(image):
    output = io.BytesIO()
    image.save(output, "PNG")
    return output.getvalue()


def decode(asset):
    return Image.open(
        io.BytesIO(base64.b64decode(asset["src"].split(",", 1)[1]))
    ).convert("RGBA")


def text_image():
    image = Image.new("RGB", (1000, 400), "white")
    font = ImageFont.load_default(size=90)
    ImageDraw.Draw(image).text((60, 130), "Hello Stickers", fill="black", font=font)
    return image


def import_data(name, data, page=None):
    return artwork.import_artwork(name, base64.b64encode(data).decode(), page)


def project():
    return {
        "format": "crycut-editor",
        "version": 1,
        "name": "Existing project",
        "background": "#ffffff",
        "border": 1,
        "borderColor": "#ffffff",
        "spacing": 3,
        "margin": 3,
        "assets": {},
        "objects": [],
    }


def image_object(**values):
    return {
        "id": "image",
        "type": "image",
        "name": "Image",
        "asset": "original",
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
        **values,
    }


@mac
def test_heic_import(tmp_path):
    source = tmp_path / "source.png"
    target = tmp_path / "source.heic"
    Image.new("RGB", (120, 80), "red").save(source)
    subprocess.run(
        ["/usr/bin/sips", "-s", "format", "heic", str(source), "--out", str(target)],
        check=True,
        capture_output=True,
    )
    asset = import_data("source.HEIC", target.read_bytes())
    image = decode(asset)
    assert image.size == (120, 80)
    assert image.getpixel((10, 10))[0] > 200


@mac
def test_pdf_pages():
    output = io.BytesIO()
    first = Image.new("RGB", (200, 100), "red")
    second = Image.new("RGB", (100, 200), "blue")
    first.save(output, "PDF", save_all=True, append_images=[second])
    data = output.getvalue()
    assert import_data("pages.pdf", data) == {"pdf": True, "pages": 2}
    one = decode(import_data("pages.pdf", data, 0))
    two = decode(import_data("pages.pdf", data, 1))
    assert one.width > one.height
    assert two.height > two.width
    assert one.getpixel((one.width // 2, one.height // 2))[0] > 200
    assert two.getpixel((two.width // 2, two.height // 2))[2] > 200
    for page in (-1, 2, True, "0"):
        with pytest.raises(ValueError):
            import_data("pages.pdf", data, page)
    with pytest.raises(ValueError):
        import_data("broken.pdf", b"not a pdf")


@mac
def test_fonts_effects_qr_and_recognition(tmp_path):
    assert "Arial" in macos_tools.fonts()

    image = Image.new("RGBA", (100, 80), (0, 0, 0, 0))
    ImageDraw.Draw(image).rectangle((20, 20, 79, 59), fill=(220, 30, 30, 255))
    original = import_data("image.png", png(image))
    for style in sorted(macos_tools.STYLES):
        effect = macos_tools.effects(
            {"image": original["src"], "effects": {"style": style, "contrast": 10}}
        )
        result = decode(effect)
        assert result.size == image.size
        assert result.getpixel((0, 0))[3] == 0
        assert result.getpixel((50, 40))[3] == 255

    inverted = macos_tools.effects(
        {"image": original["src"], "effects": {"style": "invert"}}
    )
    assert decode(inverted).getpixel((50, 40))[1] > 180

    saved = project()
    saved["assets"] = {"original": original, "processed": inverted}
    saved["objects"] = [image_object(effect={"style": "invert", "asset": "processed"})]
    editor = server.Editor(tmp_path / "data", allow_printing=False)
    editor.save_project({"project": saved})
    assert editor.list_projects()[0]["name"] == "Existing project"

    qr = decode(macos_tools.qr({"text": "https://example.com/stickers"}))
    assert qr.width == qr.height
    assert qr.getpixel((0, 0)) == (255, 255, 255, 255)
    assert qr.convert("L").getextrema() == (0, 255)

    text = import_data("text.png", png(text_image()))
    assert "Hello Stickers" in macos_tools.recognize({"image": text["src"]})["lines"]


@pytest.mark.parametrize(
    "body",
    [
        {"text": ""},
        {"text": "x" * 1001},
        {"text": "hello", "correction": "invalid"},
    ],
)
def test_invalid_qr(body):
    with pytest.raises(ValueError):
        macos_tools.qr(body)


def test_project_validation_and_portability():
    original = import_data("image.png", png(Image.new("RGB", (20, 20), "red")))
    saved = project()
    saved["assets"] = {"original": original}
    saved["objects"] = [image_object()]
    assert artwork.validate_project(saved) == saved

    text = image_object(type="text", text="Hello", font="Avenir Next", align="left")
    del text["asset"]
    saved["objects"].append({**text, "id": "text"})
    assert artwork.validate_project(saved) == saved

    saved["objects"][1]["font"] = 'Arial"; color: red'
    with pytest.raises(ValueError, match="Unsupported font"):
        artwork.validate_project(saved)
    saved["objects"][1]["font"] = "Arial"

    saved["objects"][0]["effect"] = {"style": "mono", "asset": "missing"}
    with pytest.raises(ValueError, match="missing effect"):
        artwork.validate_project(saved)
    saved["objects"][0]["effect"] = {"style": "unknown", "asset": "original"}
    with pytest.raises(ValueError, match="Unknown image effect"):
        artwork.validate_project(saved)


def test_linux_fallback(monkeypatch):
    monkeypatch.setattr(macos_tools, "available", lambda: False)
    with pytest.raises(ValueError, match="require macOS"):
        import_data("image.heic", b"data")
    assert import_data("image.png", png(Image.new("RGB", (10, 10))))["width"] == 10

    monkeypatch.setattr(macos_tools.shutil, "which", lambda name: "/usr/bin/fc-list")

    def run(*args, **kwargs):
        return subprocess.CompletedProcess(
            args, 0, stdout="DejaVu Sans\nNoto Serif,Noto Serif Local\n"
        )

    monkeypatch.setattr(macos_tools.subprocess, "run", run)
    assert macos_tools.fonts() == ["DejaVu Sans", "Noto Serif", "Noto Serif Local"]
    monkeypatch.setattr(macos_tools.shutil, "which", lambda name: None)
    assert macos_tools.fonts() == []


def test_native_request_validation(monkeypatch):
    monkeypatch.setattr(macos_bundle.sys, "platform", "darwin")
    with pytest.raises(ValueError, match="Unknown macOS action"):
        macos_bundle.native_request({"action": "unknown"})
    with pytest.raises(ValueError, match="500 characters"):
        macos_bundle.native_request({"action": "playground", "prompt": "x" * 501})


def test_capability_endpoints(tmp_path):
    editor = server.Editor(tmp_path, allow_printing=False)
    http = server.EditorServer(0, editor)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{http.server_address[1]}"
        request = urllib.request.Request(
            url + "/api/capabilities", headers={"X-Crycut-Token": editor.token}
        )
        import json

        with urllib.request.urlopen(request, timeout=10) as response:
            assert json.load(response) == {"macos": sys.platform == "darwin"}
        with urllib.request.urlopen(url + "/macos.js", timeout=10) as response:
            assert b"Built-in macOS tools" in response.read()
    finally:
        http.shutdown()
        http.server_close()
        thread.join(timeout=5)
