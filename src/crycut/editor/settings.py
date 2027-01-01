"""Persist extensible editor settings shared by the web and Mac editors."""

import copy
import fcntl
import json
import os
import re
import tempfile
import threading
import uuid
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from ..models import JsonObject

_LOCK = threading.RLock()
_VALIDATORS: dict[str, Callable[[Any], Any]] = {}
_DEFAULTS: JsonObject = {}


def register_setting(key: str, default: Any, validate: Callable[[Any], Any]) -> None:
    """Register a setting, its default value, and its validator."""
    _DEFAULTS[key] = copy.deepcopy(default)
    _VALIDATORS[key] = validate


def text(value: Any, label: str, limit: int = 200, required: bool = True) -> str:
    """Validate a short user-entered text value."""
    if not isinstance(value, str):
        raise ValueError(f"Enter {label}.")
    value = value.strip()
    if (
        (required and not value)
        or len(value) > limit
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
    ):
        raise ValueError(f"Enter {label} using at most {limit} characters.")
    return value


def https_url(value: Any) -> str:
    """Validate an HTTPS address without embedded credentials."""
    value = text(value, "an HTTPS address", 2000)
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as error:
        raise ValueError("Enter a valid HTTPS address.") from error
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or port not in (None, 443)
        or "\\" in value
        or any(ch.isspace() for ch in value)
    ):
        raise ValueError("Enter a valid HTTPS address without a username or password.")
    return value


def github_location(value: str) -> tuple[str, str, str, list[str]]:
    """Parse a GitHub repository URL, with an optional branch and subfolder."""
    parts = urlsplit(https_url(value))
    if (
        parts.hostname not in ("github.com", "www.github.com")
        or parts.query
        or parts.fragment
    ):
        raise ValueError(
            "Enter a GitHub address such as https://github.com/owner/repository."
        )
    segments = [unquote(part) for part in parts.path.strip("/").split("/")]
    if len(segments) < 2 or any(part in ("", ".", "..") for part in segments):
        raise ValueError(
            "Enter a GitHub address such as https://github.com/owner/repository."
        )
    owner, repo = segments[0], segments[1].removesuffix(".git")
    if not all(
        re.fullmatch(r"[A-Za-z0-9_.-]+", part) and part not in ("", ".", "..")
        for part in (owner, repo)
    ):
        raise ValueError("Enter a valid GitHub repository address.")
    if len(segments) == 2:
        return owner, repo, "HEAD", []
    if len(segments) >= 4 and segments[2] == "tree":
        return owner, repo, segments[3], segments[4:]
    raise ValueError(
        "Use a GitHub repository address or a /tree/branch/folder address."
    )


def builtin_repositories() -> list[JsonObject]:
    """Return the default offline and online image repositories."""
    result: list[JsonObject] = []
    for identifier, name in (
        ("fluent", "Microsoft Fluent Emoji"),
        ("noto", "Google Noto Emoji"),
        ("tabler", "Tabler Icons"),
        ("openclipart", "Openclipart"),
    ):
        result.append(
            {
                "id": f"builtin-{identifier}",
                "name": name,
                "type": "bundled",
                "location": name,
            }
        )
    result.extend(
        [
            {
                "id": "builtin-wikimedia",
                "name": "Wikimedia Commons",
                "type": "wikimedia",
                "location": "https://commons.wikimedia.org",
            },
            {
                "id": "builtin-met",
                "name": "The Metropolitan Museum of Art",
                "type": "met",
                "location": "https://www.metmuseum.org",
            },
        ]
    )
    return result


def validate_repository(value: Any) -> JsonObject:
    """Validate one image repository definition."""
    if not isinstance(value, dict):
        raise ValueError("Invalid image repository.")
    kind = value.get("type")
    identifier = text(value.get("id"), "a repository identifier", 100)
    if kind in ("bundled", "wikimedia", "met"):
        for builtin in builtin_repositories():
            if builtin["id"] == identifier and builtin["type"] == kind:
                return builtin
        raise ValueError("Unknown built-in image repository.")
    if kind not in ("folder", "github", "catalog"):
        raise ValueError(
            "Choose a local folder, GitHub repository, or online image catalog."
        )
    name = text(value.get("name"), "a repository name", 100)
    location = text(value.get("location"), "a repository location", 2000)
    if kind == "folder":
        path = Path(location).expanduser()
        if not path.is_absolute():
            raise ValueError("Enter the full path to the image folder.")
        location = str(path)
    elif kind == "github":
        github_location(location)
    else:
        https_url(location)
    result: JsonObject = {
        "id": identifier,
        "name": name,
        "type": kind,
        "location": location,
    }
    for key in ("license", "creator"):
        result[key] = text(value.get(key, ""), key, 300, required=False)
    return result


def validate_repositories(value: Any) -> list[JsonObject]:
    """Validate the complete list of image repositories."""
    if not isinstance(value, list) or len(value) > 100:
        raise ValueError("Use a list of at most 100 image repositories.")
    result = [validate_repository(item) for item in value]
    ids = [item["id"] for item in result]
    if len(set(ids)) != len(ids):
        raise ValueError("Image repository identifiers must be unique.")
    return result


def _boolean(value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError("This setting must be on or off.")
    return value


register_setting("imageRepositories", builtin_repositories(), validate_repositories)
register_setting("snapToGrid", False, _boolean)
register_setting("showCutOutlines", True, _boolean)
register_setting("keepDraftsOnQuit", False, _boolean)


def _theme(value: Any) -> str:
    if not isinstance(value, str) or value not in (
        "default",
        "dark",
        "blue",
        "purple",
        "rose",
        "warm",
        "midnight",
    ):
        raise ValueError("Choose an available theme.")
    return value


register_setting("theme", "default", _theme)


def _edited_photos(value: Any) -> str:
    if not isinstance(value, str) or value not in ("project", "new", "replace"):
        raise ValueError("Choose how to save edited photos.")
    return value


register_setting("editedPhotos", "project", _edited_photos)


@contextmanager
def _locked(storage: Path) -> Generator[None, None, None]:
    """Serialize settings access between editor processes."""
    with _LOCK:
        storage.mkdir(parents=True, exist_ok=True)
        with (storage / ".settings.lock").open("a+b") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _read(storage: Path) -> JsonObject:
    path = storage / "settings.json"
    if not path.exists():
        return {"schemaVersion": 1, **copy.deepcopy(_DEFAULTS)}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeError) as error:
        raise ValueError(
            f"Could not read {path}. The saved settings file was left unchanged."
        ) from error
    if not isinstance(value, dict):
        raise ValueError(
            f"Could not read {path}. The saved settings file was left unchanged."
        )
    for key, default in _DEFAULTS.items():
        if key in value:
            value[key] = _VALIDATORS[key](value[key])
        else:
            value[key] = copy.deepcopy(default)
    return value


def _write(storage: Path, value: JsonObject) -> None:
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=storage, prefix=".settings-", delete=False
        ) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(storage / "settings.json")
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load(storage: Path) -> JsonObject:
    """Read saved settings, supplying defaults for settings not yet saved."""
    if not (storage / "settings.json").exists():
        return {"schemaVersion": 1, **copy.deepcopy(_DEFAULTS)}
    with _locked(storage):
        return _read(storage)


def update(storage: Path, body: dict[str, Any]) -> JsonObject:
    """Apply one settings change and save it atomically."""
    action = body.get("action")
    with _locked(storage):
        value = _read(storage)
        repositories: list[JsonObject] = value["imageRepositories"]
        if action == "set":
            changes = body.get("settings")
            if not isinstance(changes, dict) or not changes:
                raise ValueError("Choose a setting to change.")
            for key, setting in changes.items():
                if key not in _VALIDATORS or key == "imageRepositories":
                    raise ValueError(f"Unknown setting: {key}")
                value[key] = _VALIDATORS[key](setting)
        elif action == "add":
            repository = body.get("repository")
            if not isinstance(repository, dict):
                raise ValueError("Enter an image repository.")
            if repository.get("type") not in ("folder", "github", "catalog"):
                raise ValueError(
                    "Choose a local folder, GitHub repository, or online image catalog."
                )
            added = validate_repository(
                {**repository, "id": "custom-" + uuid.uuid4().hex}
            )
            if added["type"] == "folder":
                folder = Path(added["location"])
                if not folder.is_dir():
                    raise ValueError(
                        "The image folder does not exist or cannot be opened."
                    )
                added["location"] = str(folder.resolve())
            for existing in repositories:
                if existing["type"] == added["type"] and existing["location"].rstrip(
                    "/"
                ) == added["location"].rstrip("/"):
                    raise ValueError("This image repository is already in the list.")
            repositories.append(added)
        elif action == "remove":
            identifier = body.get("id")
            remaining = [item for item in repositories if item["id"] != identifier]
            if len(remaining) == len(repositories):
                raise ValueError("Image repository not found.")
            value["imageRepositories"] = remaining
        elif action == "restore":
            identifier = body.get("id")
            builtin = next(
                (item for item in builtin_repositories() if item["id"] == identifier),
                None,
            )
            if builtin is None:
                raise ValueError("Built-in image repository not found.")
            if not any(item["id"] == identifier for item in repositories):
                repositories.append(builtin)
        else:
            raise ValueError("Unknown settings action.")
        value["imageRepositories"] = validate_repositories(value["imageRepositories"])
        _write(storage, value)
        return copy.deepcopy(value)


def repository(storage: Path, identifier: Any) -> JsonObject:
    """Return a configured repository, rejecting repositories that were removed."""
    for item in load(storage)["imageRepositories"]:
        if item["id"] == identifier:
            return dict(item)
    raise ValueError("This image repository is not available. Add it in Settings.")
