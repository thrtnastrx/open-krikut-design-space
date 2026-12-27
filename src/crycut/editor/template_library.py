"""Serve the bundled, offline library of editable sticker and label templates."""

import copy
import gzip
import json
import threading
from pathlib import Path
from typing import Any

from ..models import JsonObject
from .artwork import data_url

_ROOT = Path(__file__).with_name("template_data")
_LOCK = threading.Lock()
_DATA: dict[str, Any] | None = None


def _load() -> dict[str, Any]:
    """Load the bundled catalog once."""
    global _DATA
    with _LOCK:
        if _DATA is None:
            with gzip.open(_ROOT / "catalog.json.gz", "rt", encoding="utf-8") as stream:
                data = json.load(stream)
            data["index"] = {t["id"]: t for t in data["templates"]}
            _DATA = data
        return _DATA


def catalog() -> JsonObject:
    """List bundled templates and collections without artwork."""
    data = _load()
    collections = [
        {k: v for k, v in c.items() if k != "notice"} for c in data["collections"]
    ]
    names = {c["id"]: c["name"] for c in collections}
    items = []
    for t in data["templates"]:
        content = " ".join(o["text"] for o in t["objects"] if o["type"] == "text")
        items.append(
            {
                "id": t["id"],
                "name": t["name"],
                "category": t["category"],
                "collection": t["collection"],
                "search": f"{t['name']} {t['category']} {names[t['collection']]} "
                f"{t['tags']} {content}",
            }
        )
    return {"collections": collections, "templates": items}


def get_templates(body: dict[str, Any]) -> JsonObject:
    """Return selected templates and their embedded artwork."""
    ids = body.get("ids")
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= 60
        or not all(isinstance(i, str) for i in ids)
    ):
        raise ValueError("Choose between 1 and 60 templates.")
    data = _load()
    result = []
    assets: dict[str, Any] = {}
    for identifier in ids:
        template = data["index"].get(identifier)
        if template is None:
            raise ValueError("Template not found.")
        result.append(copy.deepcopy(template))
        for obj in template["objects"]:
            key = obj.get("asset")
            if key and key not in assets:
                asset = data["assets"][key]
                assets[key] = {
                    "src": data_url("image/svg+xml", asset["svg"].encode("utf-8")),
                    "width": asset["width"],
                    "height": asset["height"],
                    "kind": "svg",
                    "opaque": False,
                    "warnings": [],
                    "attribution": dict(asset["attribution"]),
                }
    return {"templates": result, "assets": assets}


def licenses() -> JsonObject:
    """Return license notices for every bundled template collection."""
    return {
        "licenses": [
            {
                "source": c["name"],
                "license": c["license"],
                "text": c["notice"],
            }
            for c in _load()["collections"]
        ]
    }
