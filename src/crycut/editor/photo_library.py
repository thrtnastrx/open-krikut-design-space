"""Persistent local library of uploaded images, shared by the Mac and web editors."""

import fcntl
import hashlib
import io
import json
import re
import tempfile
import time
from collections.abc import Generator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from ..models import JsonObject
from .artwork import data_url, number, open_raster, parse_data_url, sanitize_svg

PAGE_SIZE = 24
_ID = re.compile(r"[0-9a-f]{64}")


def _directory(storage: Path) -> Path:
    return storage / "photo-library"


@contextmanager
def _locked(storage: Path) -> Generator[Path, None, None]:
    directory = _directory(storage)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (directory / ".lock").open("a+b") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            yield directory
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _write(path: Path, content: bytes) -> None:
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _write_json(path: Path, value: Any) -> None:
    _write(path, json.dumps(value, ensure_ascii=False).encode("utf-8"))


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _id(value: Any) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("Invalid library image")
    return value


def _name(value: Any) -> str:
    if not isinstance(value, str):
        return "Image"
    clean = "".join(ch for ch in value if ord(ch) >= 32).strip()
    return clean[:120] or "Image"


def _entries(directory: Path) -> tuple[list[JsonObject], list[str]]:
    entries: list[JsonObject] = []
    warnings: list[str] = []
    for path in directory.glob("*.json"):
        if not _ID.fullmatch(path.stem):
            continue
        try:
            value = _read_json(path)
            if not isinstance(value, dict) or value.get("id") != path.stem:
                raise ValueError("Invalid metadata")
            entries.append(value)
        except (OSError, ValueError):
            warnings.append(
                "Some library images could not be read. Their files were left unchanged."
            )
    return entries, sorted(set(warnings))


def _store(
    directory: Path,
    asset: Any,
    name: Any,
    *,
    explicit: bool,
    project: Any = None,
) -> str:
    if not isinstance(asset, dict):
        raise ValueError("Invalid library image")
    mime, data = parse_data_url(asset.get("src"), 60 * 1024 * 1024)
    if mime == "image/svg+xml":
        data, _, _, _ = sanitize_svg(data)
    identifier = hashlib.sha256(data).hexdigest()
    metadata_path = directory / f"{identifier}.json"
    if metadata_path.exists():
        existing = _read_json(metadata_path)
        if not isinstance(existing, dict):
            raise ValueError(
                "Could not read an existing library image. Its files were left unchanged."
            )
        if not existing.get("removed") or not explicit:
            return identifier

    width = number(asset.get("width"), "Image width", 0.001, 100000)
    height = number(asset.get("height"), "Image height", 0.001, 100000)
    if mime == "image/svg+xml":
        thumbnail = data_url(mime, data)
    else:
        image = open_raster(data)
        image.thumbnail((320, 320))
        output = io.BytesIO()
        if image.getchannel("A").getextrema()[0] == 255:
            image.convert("RGB").save(output, format="JPEG", quality=85)
            thumbnail = data_url("image/jpeg", output.getvalue())
        else:
            image.save(output, format="PNG")
            thumbnail = data_url("image/png", output.getvalue())

    kind = asset.get("kind")
    if kind not in ("png", "jpeg", "svg"):
        kind = {"image/png": "png", "image/jpeg": "jpeg", "image/svg+xml": "svg"}[mime]
    metadata: JsonObject = {
        "id": identifier,
        "name": _name(name),
        "added": time.time(),
        "mime": mime,
        "width": width,
        "height": height,
        "kind": kind,
        "opaque": bool(asset.get("opaque", False)),
        "size": len(data),
    }
    if isinstance(project, str) and project.strip():
        metadata["project"] = _name(project)
    if isinstance(asset.get("attribution"), dict):
        from .design import validate_attribution

        validate_attribution({"attribution": asset["attribution"]})
        metadata["attribution"] = asset["attribution"]

    _write(directory / f"{identifier}.image", data)
    _write(directory / f"{identifier}.thumb", thumbnail.encode("ascii"))
    _write_json(metadata_path, metadata)
    return identifier


def add(storage: Path, asset: Any, name: Any, *, explicit: bool = True) -> str:
    """Save an image, reusing an existing copy of identical image data."""
    with _locked(storage) as directory:
        return _store(directory, asset, name, explicit=explicit)


def project_images(project: Any) -> list[tuple[JsonObject, str]]:
    """Find uploaded images in a project, excluding generated and catalog artwork."""
    if not isinstance(project, dict):
        return []
    assets = project.get("assets")
    if not isinstance(assets, dict):
        return []
    result: list[tuple[JsonObject, str]] = []
    seen: set[str] = set()

    def include(identifier: Any, name: Any) -> None:
        if not isinstance(identifier, str) or identifier in seen:
            return
        asset = assets.get(identifier)
        if not isinstance(asset, dict):
            return
        seen.add(identifier)
        if asset.get("qr") or asset.get("attribution"):
            return
        result.append((asset, _name(name)))

    def walk(objects: Any, depth: int = 0) -> None:
        if not isinstance(objects, list) or depth > 10:
            return
        for obj in objects:
            if not isinstance(obj, dict):
                continue
            merged = obj.get("merged")
            if isinstance(merged, dict):
                walk(merged.get("objects"), depth + 1)
            elif obj.get("type") == "image":
                include(obj.get("asset"), obj.get("name"))
            fill = obj.get("fillStyle")
            if isinstance(fill, dict) and fill.get("type") == "photo":
                include(fill.get("asset"), obj.get("name"))

    walk(project.get("objects"))
    return result


def _migrate_project(directory: Path, project: Any, warnings: list[str]) -> None:
    project_name = project.get("name") if isinstance(project, dict) else None
    for asset, name in project_images(project):
        try:
            _store(directory, asset, name, explicit=False, project=project_name)
        except OSError:
            raise
        except (ValueError, TypeError):
            warnings.append(
                f"Could not add “{name}” from an existing project to My photos."
            )


def _migrate_file(directory: Path, path: Path, warnings: list[str]) -> None:
    value = _read_json(path)
    if path.name == "macos-draft.json" and isinstance(value, dict):
        tabs = value.get("tabs")
        if isinstance(tabs, list):
            for tab in tabs:
                if isinstance(tab, dict):
                    _migrate_project(directory, tab.get("project"), warnings)
        else:
            _migrate_project(directory, value.get("project"), warnings)
    else:
        _migrate_project(directory, value, warnings)


def _signature(path: Path) -> list[int]:
    stat = path.stat()
    return [stat.st_mtime_ns, stat.st_size, stat.st_ino]


def _scan(storage: Path, directory: Path) -> list[str]:
    warnings: list[str] = []
    index_path = directory / "migration.json"
    try:
        index = _read_json(index_path) if index_path.exists() else {}
    except ValueError:
        index = {}
    if not isinstance(index, dict):
        index = {}

    files = [
        *sorted((storage / "projects").glob("*.json")),
        *sorted((storage / "templates").glob("*.json")),
    ]
    draft = storage / "macos-draft.json"
    if draft.exists():
        files.append(draft)
    current: dict[str, Any] = {}
    for path in files:
        key = str(path.relative_to(storage))
        try:
            signature = _signature(path)
            if index.get(key) == signature:
                current[key] = signature
                continue
            before = len(warnings)
            _migrate_file(directory, path, warnings)
            if len(warnings) == before:
                current[key] = signature
        except FileNotFoundError:
            continue
        except ValueError:
            warnings.append(
                "Could not read some saved projects or drafts. Those files were left unchanged."
            )
    if current != index:
        _write_json(index_path, current)
    return sorted(set(warnings))


def preserve_file(storage: Path, path: Path) -> None:
    """Keep images from a saved project or template before that file is deleted."""
    if not path.is_file():
        return
    with _locked(storage) as directory:
        warnings: list[str] = []
        _migrate_file(directory, path, warnings)
        if warnings:
            raise ValueError(warnings[0])


def browse(storage: Path, body: JsonObject) -> JsonObject:
    """List library images with thumbnails, searching names and source projects."""
    query = body.get("query", "")
    page = body.get("page", 0)
    if not isinstance(query, str) or len(query) > 200:
        raise ValueError("Invalid search")
    if type(page) is not int or page < 0:
        raise ValueError("Invalid page")
    with _locked(storage) as directory:
        warnings = _scan(storage, directory)
        entries, errors = _entries(directory)
        warnings.extend(errors)
        terms = query.casefold().split()
        items = [
            entry
            for entry in entries
            if not entry.get("removed")
            and all(
                term in f"{entry.get('name', '')} {entry.get('project', '')}".casefold()
                for term in terms
            )
        ]
        items.sort(
            key=lambda entry: (
                -float(entry.get("added", 0)),
                str(entry.get("name", "")),
            )
        )
        pages = max(1, (len(items) + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(page, pages - 1)
        result = []
        for entry in items[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]:
            item = dict(entry)
            try:
                item["thumbnail"] = (directory / f"{entry['id']}.thumb").read_text(
                    encoding="ascii"
                )
            except (OSError, UnicodeError):
                item["thumbnail"] = ""
            result.append(item)
        return {
            "items": result,
            "total": len(items),
            "page": page,
            "pages": pages,
            "warnings": sorted(set(warnings)),
        }


def known(storage: Path) -> JsonObject:
    """Migrate stored files and return identifiers already recorded in the library."""
    with _locked(storage) as directory:
        warnings = _scan(storage, directory)
        entries, errors = _entries(directory)
        return {
            "ids": [entry["id"] for entry in entries],
            "warnings": sorted(set(warnings + errors)),
        }


def get(storage: Path, identifier: Any) -> JsonObject:
    """Return an independent copy of a library image for embedding in a project."""
    key = _id(identifier)
    with _locked(storage) as directory:
        path = directory / f"{key}.json"
        if not path.is_file():
            raise ValueError("This image is no longer in My photos.")
        entry = _read_json(path)
        if entry.get("removed"):
            raise ValueError("This image is no longer in My photos.")
        data = (directory / f"{key}.image").read_bytes()
        asset: JsonObject = {
            "src": data_url(entry["mime"], data),
            "width": entry["width"],
            "height": entry["height"],
            "kind": entry["kind"],
            "opaque": entry["opaque"],
            "warnings": [],
        }
        if "attribution" in entry:
            asset["attribution"] = entry["attribution"]
        return {"asset": asset, "name": entry["name"]}


def _library_entry(directory: Path, identifier: str) -> JsonObject | None:
    path = directory / f"{identifier}.json"
    if not path.is_file():
        return None
    value = _read_json(path)
    if not isinstance(value, dict):
        raise ValueError(
            "Could not read an existing library image. Its files were left unchanged."
        )
    return value


def save_edited(storage: Path, body: JsonObject) -> JsonObject:
    """Save a rendered edit as a new library image or replace the imported library copy."""
    from . import settings as editor_settings

    mode = body.get("mode")
    if mode == "auto":
        mode = editor_settings.load(storage)["editedPhotos"]
    if mode not in ("new", "replace"):
        raise ValueError("Choose how to save the edited image.")
    source = _id(body.get("sourceId"))
    edited = body.get("asset")
    if not isinstance(edited, dict):
        raise ValueError("Invalid edited image")
    mime, data = parse_data_url(edited.get("src"), 60 * 1024 * 1024)
    if mime != "image/png":
        raise ValueError("Edited images must be PNG files.")
    image = open_raster(data)
    edited_id = hashlib.sha256(data).hexdigest()
    rendered: JsonObject = {
        "src": edited["src"],
        "width": image.width,
        "height": image.height,
        "kind": "png",
        "opaque": image.getchannel("A").getextrema()[0] == 255,
    }
    if isinstance(body.get("attribution"), dict):
        rendered["attribution"] = body["attribution"]

    with _locked(storage) as directory:
        _scan(storage, directory)
        current = source
        entry = _library_entry(directory, current)
        seen = {current}
        while entry is not None and entry.get("removed") and entry.get("replacedBy"):
            current = _id(entry["replacedBy"])
            if current in seen:
                raise ValueError(
                    "Could not find the original image in My photos. Save the edit as a new image."
                )
            seen.add(current)
            entry = _library_entry(directory, current)

        active = entry is not None and not entry.get("removed")
        base_name = _name(entry.get("name") if active and entry else body.get("name"))
        if active and entry and "attribution" in entry:
            rendered["attribution"] = entry["attribution"]

        if mode == "new":
            suffix = (
                " (background removed)"
                if body.get("edit") == "background"
                else " (cropped)"
            )
            if body.get("edit") == "edited":
                suffix = " (edited)"
            name = (
                base_name
                if base_name.endswith(suffix)
                else base_name[: 120 - len(suffix)] + suffix
            )
            identifier = _store(directory, rendered, name, explicit=True)
            return {
                "id": identifier,
                "mode": "new",
                "name": _read_json(directory / f"{identifier}.json")["name"],
            }

        if entry is not None and not active:
            raise ValueError(
                "The original image was removed from My photos. Save the edited image as a new image."
            )
        if not active or entry is None:
            identifier = _store(directory, rendered, base_name, explicit=True)
            return {
                "id": identifier,
                "mode": "new",
                "name": _read_json(directory / f"{identifier}.json")["name"],
            }
        if current == edited_id:
            return {"id": current, "mode": "replace", "name": base_name}

        existing = _library_entry(directory, edited_id)
        if existing is not None and not existing.get("removed"):
            # Identical images are stored once; keep the existing copy.
            name = _name(existing.get("name"))
        else:
            _store(directory, rendered, base_name, explicit=True)
            replacement = _read_json(directory / f"{edited_id}.json")
            if "added" in entry:
                replacement["added"] = entry["added"]
            if "project" in entry:
                replacement["project"] = entry["project"]
            _write_json(directory / f"{edited_id}.json", replacement)
            name = base_name

        _write_json(
            directory / f"{current}.json",
            {"id": current, "removed": True, "replacedBy": edited_id},
        )
        # The tombstone prevents saved projects and drafts from restoring the previous copy.
        for suffix_file in (".image", ".thumb"):
            with suppress(OSError):
                (directory / f"{current}{suffix_file}").unlink(missing_ok=True)
        return {"id": edited_id, "mode": "replace", "name": name}


def remove(storage: Path, identifier: Any) -> JsonObject:
    """Remove a library image and remember the removal so migration does not restore it."""
    key = _id(identifier)
    with _locked(storage) as directory:
        path = directory / f"{key}.json"
        if path.exists():
            _write_json(path, {"id": key, "removed": True})
        (directory / f"{key}.image").unlink(missing_ok=True)
        (directory / f"{key}.thumb").unlink(missing_ok=True)
    return {"removed": key}


def rename(storage: Path, identifier: Any, name: Any) -> JsonObject:
    """Change the name of a library image."""
    key = _id(identifier)
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Enter a name for the image.")
    if len(name.strip()) > 120 or any(ord(ch) < 32 for ch in name):
        raise ValueError("Enter an image name of up to 120 characters.")
    with _locked(storage) as directory:
        path = directory / f"{key}.json"
        if not path.is_file():
            raise ValueError("This image is no longer in My photos.")
        entry = _read_json(path)
        if entry.get("removed"):
            raise ValueError("This image is no longer in My photos.")
        entry["name"] = name.strip()
        _write_json(path, entry)
    return {"renamed": key}
