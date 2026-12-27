"""Browse the image repositories configured in editor settings."""

import base64
import copy
import hashlib
import http.client
import io
import ipaddress
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPMessage
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

from PIL import Image

from ..models import JsonObject
from ..version import VERSION
from . import artwork, free_images, settings

_EXTENSIONS = {".png", ".jpg", ".jpeg", ".svg"}
_PAGE = 24
_LOCK = threading.RLock()
_CACHE: OrderedDict[str, tuple[float, list[JsonObject], list[str]]] = OrderedDict()


def _public_url(url: str) -> str:
    settings.https_url(url)
    host = urlsplit(url).hostname or ""
    try:
        addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError as error:
        raise ValueError(
            f"Could not find {host}. Check your internet connection."
        ) from error
    for address in addresses:
        ip = ipaddress.ip_address(address[4][0])
        if not ip.is_global:
            raise ValueError(
                "Online image repositories must use a public internet address."
            )
    return url


class _Redirects(urllib.request.HTTPRedirectHandler):
    """Validate redirected downloads from custom repositories."""

    max_redirections = 5

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        """Check the destination before following a redirect."""
        _public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch(url: str, limit: int = artwork.MAX_IMPORT) -> bytes:
    _public_url(url)
    parts = urlsplit(url)
    encoded = urlunsplit(
        (
            parts.scheme,
            parts.netloc,
            quote(parts.path, safe="/%:@!$&'()*+,;=-._~"),
            quote(parts.query, safe="/%?:@!$&'()*+,;=-._~"),
            "",
        )
    )
    request = urllib.request.Request(
        encoded,
        headers={
            "User-Agent": f"OpenKrikutDesignSpace/{VERSION} (local sticker editor)",
            "Accept-Encoding": "identity",
        },
    )
    started = time.monotonic()
    try:
        with urllib.request.build_opener(_Redirects()).open(
            request, timeout=10
        ) as response:
            chunks: list[bytes] = []
            size = 0
            while True:
                chunk = response.read(64 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise ValueError("A file in this image repository is too large.")
                if time.monotonic() - started > 30:
                    raise ValueError("The image repository took too long to respond.")
                chunks.append(chunk)
            return b"".join(chunks)
    except urllib.error.HTTPError as error:
        error.close()
        if error.code in (403, 429):
            raise ValueError(
                "The image repository refused the request or its rate limit was reached. Try again later."
            ) from error
        raise ValueError(f"The image repository returned HTTP {error.code}.") from error
    except (urllib.error.URLError, OSError, http.client.HTTPException) as error:
        raise ValueError("Could not connect to the image repository.") from error


def _json(url: str) -> Any:
    try:
        return json.loads(_fetch(url, 8 * 1024 * 1024))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ValueError("The image repository did not return valid JSON.") from error


def _optional(value: Any, default: str = "") -> str:
    return value.strip()[:1000] if isinstance(value, str) and value.strip() else default


def _entry(
    repo: JsonObject,
    key: str,
    name: str,
    location: str,
    metadata: dict[str, Any] | None = None,
) -> JsonObject:
    metadata = metadata or {}
    digest = hashlib.sha256(f"{repo['id']}\0{key}".encode()).hexdigest()[:24]
    tags = metadata.get("tags", [])
    if not isinstance(tags, list):
        tags = []
    source_url = _optional(metadata.get("sourceUrl"))
    if not source_url:
        source_url = location if repo["type"] != "folder" else ""
    return {
        "id": f"repo-{digest}",
        "repository": repo["id"],
        "name": name[:120] or "Image",
        "source": repo["name"],
        "tags": [tag[:100] for tag in tags[:30] if isinstance(tag, str)],
        "location": location,
        "thumbnailLocation": _optional(metadata.get("thumbnail")),
        "attribution": {
            "source": repo["name"],
            "title": name[:1000],
            "creator": _optional(metadata.get("creator"), repo.get("creator", "")),
            "license": _optional(
                metadata.get("license"), repo.get("license", "") or "Not specified"
            ),
            "licenseUrl": _optional(metadata.get("licenseUrl")),
            "url": source_url,
        },
    }


def _local_path(repo: JsonObject, relative: str) -> Path:
    root = Path(repo["location"]).resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError("The image is outside its repository folder.")
    return path


def _folder(repo: JsonObject) -> tuple[list[JsonObject], list[str]]:
    root = Path(repo["location"])
    if not root.is_dir():
        raise ValueError(
            "The image folder is unavailable. Check its location in Settings."
        )
    root = root.resolve()
    entries: list[JsonObject] = []
    warnings: list[str] = []
    for directory, folders, files in os.walk(root, followlinks=False):
        folders[:] = sorted(name for name in folders if not name.startswith("."))
        for name in sorted(files):
            path = Path(directory) / name
            if name.startswith(".") or path.suffix.lower() not in _EXTENSIONS:
                continue
            relative = path.relative_to(root).as_posix()
            try:
                resolved = _local_path(repo, relative)
                if not resolved.is_file():
                    continue
            except (ValueError, OSError):
                continue
            tags = list(PurePosixPath(relative).parent.parts)
            entries.append(
                _entry(
                    repo,
                    relative,
                    path.stem.replace("_", " "),
                    relative,
                    {"tags": tags},
                )
            )
            if len(entries) >= 5000:
                warnings.append(
                    "This folder contains many images; the first 5,000 are listed."
                )
                return entries, warnings
    return entries, warnings


def _github(repo: JsonObject) -> tuple[list[JsonObject], list[str]]:
    owner, name, branch, folder = settings.github_location(repo["location"])
    api = (
        f"https://api.github.com/repos/{quote(owner, safe='')}/{quote(name, safe='')}"
        f"/git/trees/{quote(branch, safe='')}?recursive=1"
    )
    data = _json(api)
    if not isinstance(data, dict) or not isinstance(data.get("tree"), list):
        raise ValueError("GitHub returned an invalid repository listing.")
    prefix = "/".join(folder) + "/" if folder else ""
    entries: list[JsonObject] = []
    warnings: list[str] = []
    if data.get("truncated"):
        warnings.append("GitHub returned only part of this large repository.")
    for item in data["tree"]:
        if not isinstance(item, dict) or item.get("type") != "blob":
            continue
        path = item.get("path")
        if not isinstance(path, str) or not path.startswith(prefix):
            continue
        pure = PurePosixPath(path)
        if pure.suffix.lower() not in _EXTENSIONS or any(
            part.startswith(".") for part in pure.parts
        ):
            continue
        size = item.get("size")
        if isinstance(size, int) and size > artwork.MAX_IMPORT:
            continue
        suffix = "/".join(
            quote(part, safe="") for part in [owner, name, branch, *pure.parts]
        )
        entries.append(
            _entry(
                repo,
                path,
                pure.stem.replace("_", " ").replace("-", " "),
                "https://raw.githubusercontent.com/" + suffix,
                {
                    "tags": list(pure.parent.parts),
                    "sourceUrl": "https://github.com/"
                    + "/".join(
                        quote(part, safe="")
                        for part in [owner, name, "blob", branch, *pure.parts]
                    ),
                },
            )
        )
        if len(entries) >= 5000:
            warnings.append(
                "This repository contains many images; the first 5,000 are listed."
            )
            break
    return entries, warnings


def _catalog(repo: JsonObject) -> tuple[list[JsonObject], list[str]]:
    base = repo["location"]
    data = _json(base)
    if isinstance(data, dict):
        defaults = data
        items = data.get("images", data.get("items"))
    else:
        defaults = {}
        items = data
    if not isinstance(items, list):
        raise ValueError('The online catalog must contain an "images" list.')
    entries: list[JsonObject] = []
    skipped = 0
    seen: set[str] = set()
    for item in items[:5000]:
        try:
            if isinstance(item, str):
                item = {"url": item}
            if not isinstance(item, dict):
                raise ValueError("Invalid image")
            address = item.get("url", item.get("file"))
            if not isinstance(address, str) or not address:
                raise ValueError("Missing image address")
            location = settings.https_url(urljoin(base, address))
            if location in seen:
                continue
            seen.add(location)
            metadata = dict(item)
            for key in ("creator", "license", "licenseUrl"):
                if not metadata.get(key) and defaults.get(key):
                    metadata[key] = defaults[key]
            thumbnail = item.get("thumbnail")
            metadata["thumbnail"] = (
                settings.https_url(urljoin(base, thumbnail))
                if isinstance(thumbnail, str) and thumbnail
                else ""
            )
            source = item.get("sourceUrl")
            metadata["sourceUrl"] = (
                settings.https_url(urljoin(base, source))
                if isinstance(source, str) and source
                else location
            )
            name = _optional(
                item.get("name"), PurePosixPath(urlsplit(location).path).stem
            )
            entries.append(_entry(repo, location, name or "Image", location, metadata))
        except ValueError:
            skipped += 1
    warnings = [f"Skipped {skipped} invalid catalog entries."] if skipped else []
    if len(items) > 5000:
        warnings.append(
            "This catalog contains many images; the first 5,000 are listed."
        )
    return entries, warnings


def _key(storage: Path, repo: JsonObject) -> str:
    return str(storage.resolve()) + "\0" + json.dumps(repo, sort_keys=True)


def _listing(
    storage: Path, repo: JsonObject, refresh: bool = False
) -> tuple[list[JsonObject], list[str]]:
    if repo["type"] == "folder":
        return _folder(repo)
    key = _key(storage, repo)
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and not refresh and time.monotonic() - cached[0] < 600:
            return cached[1], cached[2]
    loader = _github if repo["type"] == "github" else _catalog
    entries, warnings = loader(repo)
    with _LOCK:
        _CACHE[key] = (time.monotonic(), entries, warnings)
        _CACHE.move_to_end(key)
        while len(_CACHE) > 20:
            _CACHE.popitem(last=False)
    return entries, warnings


def _read(repo: JsonObject, location: str) -> tuple[bytes, str]:
    if repo["type"] == "folder":
        path = _local_path(repo, location)
        if path.stat().st_size > artwork.MAX_IMPORT:
            raise ValueError("The image is larger than 15 MB.")
        data = path.read_bytes()
    else:
        data = _fetch(location)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return data, ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return data, ".jpg"
    if b"<svg" in data[:4096].lower() or (
        location.lower().split("?")[0].endswith(".svg") and b"<svg" in data.lower()
    ):
        return data.replace(b"currentColor", b"#20343b"), ".svg"
    raise ValueError("Use a PNG, JPEG, or SVG image.")


def _asset(data: bytes, suffix: str) -> JsonObject:
    if suffix != ".svg":
        image = artwork.open_raster(data)
        if max(image.size) > 2048:
            image.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
            output = io.BytesIO()
            image.save(output, format="PNG")
            data = output.getvalue()
            suffix = ".png"
    return artwork.import_artwork(
        "image" + suffix, base64.b64encode(data).decode("ascii")
    )


def _thumbnail(repo: JsonObject, entry: JsonObject) -> JsonObject | None:
    try:
        data, suffix = _read(repo, entry["thumbnailLocation"] or entry["location"])
        if suffix == ".svg":
            svg, _, _, _ = artwork.sanitize_svg(data)
            thumbnail = artwork.data_url("image/svg+xml", svg)
        else:
            image = artwork.open_raster(data)
            image.thumbnail((240, 240), Image.Resampling.LANCZOS)
            output = io.BytesIO()
            image.save(output, format="PNG")
            thumbnail = artwork.data_url("image/png", output.getvalue())
    except (ValueError, OSError, Image.DecompressionBombError):
        return None
    result = {
        key: copy.deepcopy(entry[key])
        for key in ("id", "repository", "name", "source", "tags", "attribution")
    }
    result["thumbnail"] = thumbnail
    return result


def _query(body: dict[str, Any]) -> str:
    query = body.get("query", "")
    if not isinstance(query, str) or len(query) > 200:
        raise ValueError("Use a search term of 200 characters or fewer.")
    return " ".join(query.split())


def _matches(item: JsonObject, query: str) -> bool:
    haystack = " ".join([item["name"], item["source"], *item["tags"]]).casefold()
    return all(word in haystack for word in query.casefold().split())


def _bundled_repository(
    source: str, repositories: list[JsonObject]
) -> JsonObject | None:
    return next(
        (
            repo
            for repo in repositories
            if repo["type"] == "bundled" and repo["location"] == source
        ),
        None,
    )


def browse(storage: Path, body: dict[str, Any]) -> JsonObject:
    """List or search images in one configured repository or all offline collections."""
    repositories: list[JsonObject] = settings.load(storage)["imageRepositories"]
    query = _query(body)
    identifier = body.get("repository", "all")
    page = body.get("page", 0)
    if not isinstance(page, int) or isinstance(page, bool) or page < 0:
        raise ValueError("Invalid image page.")
    if identifier == "all":
        selected = [repo for repo in repositories if repo["type"] == "bundled"]
    else:
        selected = [settings.repository(storage, identifier)]

    if len(selected) == 1 and selected[0]["type"] in ("wikimedia", "met"):
        repo = selected[0]
        if not query:
            return {"items": [], "total": 0, "pages": 1, "page": 0, "warnings": []}
        result = free_images.search({"provider": repo["type"], "query": query})
        settings.repository(storage, repo["id"])
        items = [{**item, "repository": repo["id"]} for item in result["items"]]
        return {
            "items": items,
            "total": len(items),
            "pages": 1,
            "page": 0,
            "warnings": result.get("warnings", []),
        }

    warnings: list[str] = []
    if identifier == "all" or (selected and selected[0]["type"] == "bundled"):
        allowed = {repo["location"]: repo["id"] for repo in selected}
        bundled = [
            {**item, "repository": allowed[item["source"]]}
            for item in free_images.catalog()["items"]
            if item["source"] in allowed
        ]
        matches = [item for item in bundled if _matches(item, query)]
        pages = max(1, (len(matches) + _PAGE - 1) // _PAGE)
        page = min(page, pages - 1)
        return {
            "items": matches[page * _PAGE : (page + 1) * _PAGE],
            "total": len(matches),
            "pages": pages,
            "page": page,
            "warnings": warnings,
        }

    repo = selected[0]
    entries, warnings = _listing(storage, repo, body.get("refresh") is True)
    matches = [item for item in entries if _matches(item, query)]
    pages = max(1, (len(matches) + _PAGE - 1) // _PAGE)
    page = min(page, pages - 1)
    visible = matches[page * _PAGE : (page + 1) * _PAGE]
    with ThreadPoolExecutor(max_workers=6) as pool:
        loaded = list(pool.map(lambda entry: _thumbnail(repo, entry), visible))
    items = [item for item in loaded if item is not None]
    warnings = list(warnings)
    if len(items) != len(visible):
        warnings.append(
            f"Could not display {len(visible) - len(items)} image(s) on this page."
        )
    settings.repository(storage, repo["id"])
    return {
        "items": items,
        "total": len(matches),
        "pages": pages,
        "page": page,
        "warnings": warnings,
    }


def get_image(storage: Path, body: dict[str, Any]) -> JsonObject:
    """Download or read an image from a configured repository."""
    repo = settings.repository(storage, body.get("repository"))
    identifier = body.get("id")
    if not isinstance(identifier, str):
        raise ValueError("Choose an image to add.")
    if repo["type"] == "bundled":
        item = next(
            (
                item
                for item in free_images.catalog()["items"]
                if item["id"] == identifier
            ),
            None,
        )
        if item is None or item["source"] != repo["location"]:
            raise ValueError("This image is not in the selected repository.")
        return free_images.get_image({"id": identifier})
    if repo["type"] in ("wikimedia", "met"):
        if not identifier.startswith(repo["type"] + "-"):
            raise ValueError("This image is not in the selected repository.")
        return free_images.get_image({"id": identifier})
    entries, _ = _listing(storage, repo)
    entry = next((item for item in entries if item["id"] == identifier), None)
    if entry is None:
        raise ValueError("This image is no longer available. Refresh the repository.")
    data, suffix = _read(repo, entry["location"])
    asset = _asset(data, suffix)
    asset["name"] = entry["name"]
    asset["attribution"] = copy.deepcopy(entry["attribution"])
    return asset


def licenses(storage: Path) -> JsonObject:
    """Return license texts for the enabled bundled collections."""
    repositories = settings.load(storage)["imageRepositories"]
    return {
        "licenses": [
            item
            for item in free_images.catalog()["licenses"]
            if _bundled_repository(item["source"], repositories) is not None
        ]
    }
