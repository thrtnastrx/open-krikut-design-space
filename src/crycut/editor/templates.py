"""Persist reusable user templates alongside editor projects."""

import hashlib
import json
import tempfile
from pathlib import Path
from typing import Any

from ..models import JsonObject
from .artwork import project_name, validate_project


def _path(storage: Path, name: str) -> Path:
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()
    return storage / "templates" / f"{digest}.json"


def list_templates(storage: Path) -> JsonObject:
    """List saved user templates."""
    result: list[JsonObject] = []
    directory = storage / "templates"
    if directory.exists():
        for path in sorted(directory.glob("*.json")):
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
                result.append({"name": value["name"], "objects": len(value["objects"])})
            except (OSError, ValueError, KeyError, TypeError):
                continue
    result.sort(key=lambda item: str(item["name"]).casefold())
    return {"templates": result}


def template_action(storage: Path, action: str, body: dict[str, Any]) -> JsonObject:
    """Save, open, or delete a user template."""
    if action == "save":
        project = validate_project(body.get("project"))
        name = project_name(project["name"])
        path = _path(storage, name)
        if path.exists() and body.get("overwrite") is not True:
            from .server import Conflict

            raise Conflict(f'A template named "{name}" already exists.')
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent, delete=False
            ) as stream:
                temporary = Path(stream.name)
                json.dump(project, stream, ensure_ascii=False)
            temporary.replace(path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return {"name": name}
    name = project_name(body.get("name"))
    path = _path(storage, name)
    if action == "open":
        if not path.is_file():
            raise ValueError("Saved template not found")
        return {
            "project": validate_project(json.loads(path.read_text(encoding="utf-8")))
        }
    if action == "delete":
        from . import photo_library

        photo_library.preserve_file(storage, path)
        path.unlink(missing_ok=True)
        return {"deleted": name}
    raise ValueError("Unknown template action")
