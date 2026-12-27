"""Offline sticker artwork and optional public-domain online image search."""

import base64
import copy
import gzip
import html
import http.client
import io
import json
import re
import threading
import time
import urllib.error
import urllib.request
import zipfile
from collections import OrderedDict
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from html.parser import HTMLParser
from http.client import HTTPMessage
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

from PIL import Image

from . import artwork

_ROOT = Path(__file__).with_name("free_images")
_USER_AGENT = (
    "OpenKrikutDesignSpace/0.1 (local sticker editor; "
    "https://github.com/vavkamil/crycut)"
)
_CC0 = "https://creativecommons.org/publicdomain/zero/1.0/"
_PDM = "https://creativecommons.org/publicdomain/mark/1.0/"
_PD = "https://commons.wikimedia.org/wiki/Commons:Public_domain"
_WIKI_HOSTS = frozenset(
    {"commons.wikimedia.org", "upload.wikimedia.org", "thumb.wikimedia.org"}
)
_MET_HOSTS = frozenset({"collectionapi.metmuseum.org", "images.metmuseum.org"})
_ALLOWED_HOSTS = _WIKI_HOSTS | _MET_HOSTS
_PROVIDER_HOSTS = {"wikimedia": _WIKI_HOSTS, "met": _MET_HOSTS}
_PROVIDER_NAMES = {
    "wikimedia": "Wikimedia Commons",
    "met": "The Metropolitan Museum of Art",
}
_TIMEOUT = 10
_SEARCH_SECONDS = 60
_LIMIT = 12
_WORKERS = 4
_JSON_LIMIT = 4 * 1024 * 1024
_THUMB_LIMIT = 6 * 1024 * 1024
_IMAGE_LIMIT = artwork.MAX_IMPORT
_CACHE_SECONDS = 3600
_LOCK = threading.RLock()
_SEARCH_CACHE: OrderedDict[tuple[str, str], tuple[float, dict[str, Any]]] = (
    OrderedDict()
)
_ONLINE: OrderedDict[str, dict[str, Any]] = OrderedDict()
_ASSET_CACHE: OrderedDict[str, dict[str, Any]] = OrderedDict()
_MET_CACHE: OrderedDict[int, tuple[float, dict[str, Any]]] = OrderedDict()


class _TextParser(HTMLParser):
    """Extract readable text from provider metadata."""

    def __init__(self) -> None:
        """Initialize the parser state."""
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Track hidden elements and separate block elements."""
        del attrs
        if tag in ("script", "style"):
            self.hidden += 1
        elif tag in ("br", "div", "p", "li", "tr"):
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        """Restore text collection after hidden elements."""
        if tag in ("script", "style") and self.hidden:
            self.hidden -= 1
        elif tag in ("div", "p", "li", "tr"):
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        """Collect visible text."""
        if not self.hidden:
            self.parts.append(data)


def _text(value: Any, limit: int = 500) -> str:
    if not isinstance(value, str):
        return ""
    text = value
    for _ in range(3):
        parser = _TextParser()
        parser.feed(text)
        parser.close()
        cleaned = "".join(parser.parts)
        decoded = html.unescape(cleaned)
        if decoded == text:
            break
        text = decoded
    text = re.sub(r"[\x00-\x1f\x7f]", " ", text)
    # Commons sometimes appends raw Wikidata label markup to titles.
    text = re.sub(r"\s*(?:label|title)\s+QS:.*$", "", text, flags=re.DOTALL)
    return " ".join(text.split())[:limit].strip()


def _check_url(url: Any, hosts: frozenset[str] = _ALLOWED_HOSTS) -> str:
    if not isinstance(url, str) or not url:
        raise ValueError("The image provider returned an invalid download address.")
    if "\\" in url or any(ord(ch) <= 32 or ord(ch) == 127 for ch in url):
        raise ValueError("The image provider returned an invalid download address.")
    try:
        parts = urlsplit(url)
        port = parts.port
        host = parts.hostname
    except ValueError as error:
        raise ValueError(
            "The image provider returned an invalid download address."
        ) from error
    if (
        parts.scheme != "https"
        or host not in hosts
        or parts.username is not None
        or parts.password is not None
        or port not in (None, 443)
    ):
        raise ValueError("The image download address is not an allowed HTTPS provider.")
    return url


class _Redirects(urllib.request.HTTPRedirectHandler):
    """Allow redirects only to the current provider's approved hosts."""

    max_redirections = 5

    def __init__(self, hosts: frozenset[str]) -> None:
        """Store the hosts permitted for this request."""
        super().__init__()
        self.hosts = hosts

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        """Validate a redirect before following it."""
        hosts = self.hosts
        source = urlsplit(req.full_url).hostname
        # The Met's official image server redirects image files to its second server.
        if self.hosts == _MET_HOSTS and source in (
            "images.metmuseum.org",
            "images2.metmuseum.org",
        ):
            hosts = frozenset({"images.metmuseum.org", "images2.metmuseum.org"})
        _check_url(newurl, hosts)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch(url: str, provider: str, limit: int) -> bytes:
    hosts = _PROVIDER_HOSTS[provider]
    _check_url(url, hosts)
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
        headers={"User-Agent": _USER_AGENT, "Accept-Encoding": "identity"},
    )
    opener = urllib.request.build_opener(_Redirects(hosts))
    started = time.monotonic()
    name = _PROVIDER_NAMES[provider]
    try:
        with opener.open(request, timeout=_TIMEOUT) as response:
            final_hosts = hosts
            if provider == "met" and urlsplit(url).hostname == "images.metmuseum.org":
                final_hosts = hosts | {"images2.metmuseum.org"}
            _check_url(response.geturl(), final_hosts)
            length = response.headers.get("Content-Length")
            if length and length.isdigit() and int(length) > limit:
                raise ValueError(f"The file from {name} is too large.")
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = response.read1(64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > limit:
                    raise ValueError(f"The file from {name} is too large.")
                if time.monotonic() - started > 30:
                    raise ValueError(
                        f"The download from {name} timed out. Try again later."
                    )
                chunks.append(chunk)
            data = b"".join(chunks)
    except urllib.error.HTTPError as error:
        error.close()
        if error.code == 429:
            raise ValueError(
                f"{name} is receiving too many requests. Try again in a moment."
            ) from error
        if error.code == 403:
            raise ValueError(
                f"{name} refused the request (HTTP 403). Try again later."
            ) from error
        raise ValueError(f"{name} returned an error (HTTP {error.code}).") from error
    except (urllib.error.URLError, OSError, http.client.HTTPException) as error:
        raise ValueError(
            f"Could not connect to {name}. Check your internet connection and try again."
        ) from error
    if not data:
        raise ValueError(f"{name} returned an empty file.")
    return data


def _json(url: str, provider: str) -> dict[str, Any]:
    data = _fetch(url, provider, _JSON_LIMIT)
    try:
        result = json.loads(data)
    except (ValueError, UnicodeError) as error:
        raise ValueError(
            f"{_PROVIDER_NAMES[provider]} returned an invalid response."
        ) from error
    if not isinstance(result, dict):
        raise ValueError(f"{_PROVIDER_NAMES[provider]} returned an invalid response.")
    if "error" in result:
        error_info = result["error"]
        detail = _text(error_info.get("info")) if isinstance(error_info, dict) else ""
        raise ValueError(
            f"{_PROVIDER_NAMES[provider]} could not complete the request."
            + (f" {detail}" if detail else "")
        )
    return result


def _format(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    raise ValueError("The image provider returned an unsupported image format.")


def _thumbnail(data: bytes) -> str:
    _format(data)
    image = artwork.open_raster(data)
    image.thumbnail((240, 240), Image.Resampling.LANCZOS)
    output = io.BytesIO()
    if image.getchannel("A").getextrema()[0] == 255:
        image.convert("RGB").save(output, format="JPEG", quality=82, optimize=True)
        return artwork.data_url("image/jpeg", output.getvalue())
    image.save(output, format="PNG", optimize=True)
    return artwork.data_url("image/png", output.getvalue())


def _import(data: bytes) -> dict[str, Any]:
    suffix = _format(data)
    image = artwork.open_raster(data)
    if max(image.size) > 2048:
        image.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
        output = io.BytesIO()
        if suffix == ".jpg":
            image.convert("RGB").save(output, format="JPEG", quality=92)
        else:
            image.save(output, format="PNG")
        data = output.getvalue()
    return artwork.import_artwork(
        "image" + suffix, base64.b64encode(data).decode("ascii")
    )


def _bundled_path(relative: str) -> Path:
    path = (_ROOT / relative).resolve()
    if not path.is_relative_to(_ROOT.resolve()):
        raise ValueError("Invalid bundled image path.")
    return path


_BUNDLE_LOCK = threading.RLock()


@lru_cache(maxsize=1)
def _archive(path: Path) -> zipfile.ZipFile:
    return zipfile.ZipFile(path)


def _bundled_read(relative: str) -> bytes:
    """Read one bundled image without loading the rest of the collection."""
    try:
        if (_ROOT / "library.zip").is_file() and not relative.startswith("licenses/"):
            with _BUNDLE_LOCK:
                return _archive(_ROOT / "library.zip").read(relative)
        return _bundled_path(relative).read_bytes()
    except (OSError, KeyError, zipfile.BadZipFile) as error:
        raise OSError("Could not read this bundled image.") from error


@lru_cache(maxsize=1)
def _catalog() -> dict[str, Any]:
    try:
        compressed = _ROOT / "manifest.json.gz"
        if compressed.is_file():
            manifest = json.loads(gzip.decompress(compressed.read_bytes()))
        else:
            manifest = json.loads((_ROOT / "manifest.json").read_text(encoding="utf-8"))
        items = []
        for entry in manifest["items"]:
            items.append(
                {
                    "id": entry["id"],
                    "name": entry["name"],
                    "source": entry["source"],
                    "tags": entry["tags"],
                    "attribution": entry["attribution"],
                }
            )
        licenses = [
            {
                "source": entry["source"],
                "license": entry["license"],
                "text": _bundled_path(entry["file"]).read_text(encoding="utf-8"),
            }
            for entry in manifest["licenses"]
        ]
        return {
            "items": items,
            "licenses": licenses,
            "files": {entry["id"]: entry["file"] for entry in manifest["items"]},
            "thumbnails": {
                entry["id"]: entry["thumbnail"] for entry in manifest["items"]
            },
            "index": {entry["id"]: entry for entry in items},
            "search": {
                entry["id"]: " ".join(
                    [entry["name"], entry["source"], *entry["tags"]]
                ).casefold()
                for entry in items
            },
        }
    except (OSError, EOFError, ValueError, KeyError, TypeError) as error:
        raise ValueError("Could not read the bundled free image collection.") from error


def catalog() -> dict[str, Any]:
    """Return the bundled offline image metadata and license texts."""
    data = _catalog()
    return copy.deepcopy({"items": data["items"], "licenses": data["licenses"]})


def bundled_page(
    allowed: dict[str, str], query: str, page: int, size: int
) -> dict[str, Any]:
    """Search offline metadata and load thumbnails for a single page."""
    data = _catalog()
    words = query.casefold().split()
    matches = [
        item
        for item in data["items"]
        if item["source"] in allowed
        and all(word in data["search"][item["id"]] for word in words)
    ]
    pages = max(1, (len(matches) + size - 1) // size)
    page = min(page, pages - 1)
    items = []
    try:
        for item in matches[page * size : (page + 1) * size]:
            path = data["thumbnails"][item["id"]]
            mime = "image/svg+xml" if path.endswith(".svg") else "image/png"
            items.append(
                {
                    **copy.deepcopy(item),
                    "repository": allowed[item["source"]],
                    "thumbnail": artwork.data_url(mime, _bundled_read(path)),
                }
            )
    except OSError as error:
        raise ValueError("Could not read the bundled free image collection.") from error
    return {"items": items, "total": len(matches), "pages": pages, "page": page}


def bundled_metadata(identifier: str) -> dict[str, Any] | None:
    """Return metadata for one bundled image."""
    item = _catalog()["index"].get(identifier)
    return copy.deepcopy(item) if item is not None else None


def bundled_licenses() -> list[dict[str, Any]]:
    """Return the license texts for the bundled collections."""
    return copy.deepcopy(_catalog()["licenses"])


def _meta(info: dict[str, Any], key: str) -> str:
    metadata = info.get("extmetadata")
    if not isinstance(metadata, dict):
        return ""
    entry = metadata.get(key)
    if not isinstance(entry, dict):
        return ""
    return _text(entry.get("value"), 2000)


def _license_kind(url: str) -> str | None:
    if url.startswith("//"):
        url = "https:" + url
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if (
        parts.scheme not in ("http", "https")
        or parts.username is not None
        or parts.password is not None
        or port not in (None, 443)
        or parts.query
        or parts.fragment
    ):
        return None
    host = (parts.hostname or "").lower()
    path = parts.path.rstrip("/")
    if host in ("creativecommons.org", "www.creativecommons.org"):
        match = re.fullmatch(
            r"/publicdomain/(zero|mark)/1\.0(?:/(?:deed|legalcode)(?:\.[a-zA-Z-]+)?)?",
            path,
        )
        if match:
            return "cc0" if match.group(1) == "zero" else "pdm"
    if host == "commons.wikimedia.org" and path == "/wiki/Commons:Public_domain":
        return "pd"
    return None


def _wiki_license(info: dict[str, Any]) -> tuple[str, str] | None:
    metadata = info.get("extmetadata")
    if not isinstance(metadata, dict):
        return None
    short = _meta(info, "LicenseShortName").casefold()
    url = _meta(info, "LicenseUrl")
    code = _meta(info, "License").casefold()
    if _meta(info, "Restrictions") or _meta(info, "NonFree").casefold() in (
        "true",
        "1",
        "yes",
    ):
        return None
    kind = _license_kind(url) if url else None
    if short in ("cc0", "cc0 1.0", "cc0 1.0 universal"):
        if kind == "cc0" and code in ("", "cc0", "cc-zero", "cc0-1.0"):
            return "CC0-1.0", _CC0
        return None
    if short in ("public domain mark", "public domain mark 1.0", "pdm", "pdm 1.0"):
        if kind == "pdm" and code in ("", "pdm", "pd", "pdm-1.0"):
            return "Public Domain Mark", _PDM
        return None
    if short == "public domain" and code in ("", "pd"):
        if not url or kind == "pd":
            return "Public domain", _PD
        if kind == "pdm":
            return "Public Domain Mark", _PDM
    return None


def _wiki_query(params: dict[str, Any], width: int) -> list[dict[str, Any]]:
    query = {
        "action": "query",
        "format": "json",
        "formatversion": 2,
        "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata",
        "iiurlwidth": width,
        "iiextmetadatafilter": (
            "LicenseShortName|LicenseUrl|License|Copyrighted|Restrictions|NonFree|"
            "Artist|ObjectName"
        ),
        **params,
    }
    data = _json(
        "https://commons.wikimedia.org/w/api.php?" + urlencode(query), "wikimedia"
    )
    result = data.get("query", {})
    if not isinstance(result, dict):
        raise ValueError("Wikimedia Commons returned an invalid response.")
    pages = result.get("pages", [])
    if not isinstance(pages, list):
        raise ValueError("Wikimedia Commons returned an invalid response.")
    valid = [page for page in pages if isinstance(page, dict)]
    return sorted(
        valid,
        key=lambda page: (
            page.get("index", 0) if isinstance(page.get("index", 0), int) else 0
        ),
    )


_WIKI_MIMES = {
    "image/jpeg",
    "image/png",
    "image/svg+xml",
    "image/gif",
    "image/tiff",
    "image/webp",
}


def _wiki_candidate(page: dict[str, Any], query: str) -> dict[str, Any] | None:
    page_id = page.get("pageid")
    title = page.get("title")
    images = page.get("imageinfo")
    if (
        not isinstance(page_id, int)
        or isinstance(page_id, bool)
        or not isinstance(title, str)
        or not title.startswith("File:")
        or not isinstance(images, list)
        or not images
        or not isinstance(images[0], dict)
    ):
        return None
    info = images[0]
    if info.get("mime") not in _WIKI_MIMES:
        return None
    license_info = _wiki_license(info)
    if license_info is None:
        return None
    thumb = info.get("thumburl")
    if not thumb and info.get("mime") in ("image/jpeg", "image/png"):
        thumb = info.get("url")
    try:
        thumb = _check_url(thumb, _WIKI_HOSTS)
    except ValueError:
        return None
    fallback = Path(title[5:]).stem.replace("_", " ")
    name = (
        _text(_meta(info, "ObjectName"), 120)
        or _text(fallback, 120)
        or "Wikimedia image"
    )
    attribution = {
        "source": "Wikimedia Commons",
        "title": _text(_meta(info, "ObjectName")) or _text(title[5:]),
        "creator": _text(_meta(info, "Artist")) or "Unknown",
        "license": license_info[0],
        "licenseUrl": license_info[1],
        "url": "https://commons.wikimedia.org/wiki/"
        + quote(title.replace(" ", "_"), safe=":"),
    }
    return {
        "provider": "wikimedia",
        "pageid": page_id,
        "thumbnail_url": thumb,
        "item": {
            "id": f"wikimedia-{page_id}",
            "name": name,
            "source": "Wikimedia Commons",
            "tags": [query],
            "attribution": attribution,
        },
    }


def _met_candidate(obj: dict[str, Any], query: str) -> dict[str, Any] | None:
    object_id = obj.get("objectID")
    primary = obj.get("primaryImage")
    if (
        obj.get("isPublicDomain") is not True
        or not isinstance(primary, str)
        or not primary.strip()
        or not isinstance(object_id, int)
        or isinstance(object_id, bool)
    ):
        return None
    small = obj.get("primaryImageSmall")
    small = small if isinstance(small, str) and small.strip() else primary
    try:
        _check_url(primary, _MET_HOSTS)
        _check_url(small, _MET_HOSTS)
    except ValueError:
        return None
    title = _text(obj.get("title")) or "Untitled artwork"
    tags: list[str] = []
    raw_tags = obj.get("tags")
    if isinstance(raw_tags, list):
        for tag in raw_tags[:12]:
            if isinstance(tag, dict):
                term = _text(tag.get("term"), 80)
                if term and term not in tags:
                    tags.append(term)
    return {
        "provider": "met",
        "object_id": object_id,
        "thumbnail_url": small,
        "image_url": primary,
        "item": {
            "id": f"met-{object_id}",
            "name": title[:120],
            "source": "The Metropolitan Museum of Art",
            "tags": tags or [query],
            "attribution": {
                "source": "The Metropolitan Museum of Art",
                "title": title,
                "creator": _text(obj.get("artistDisplayName")) or "Unknown",
                "license": "CC0-1.0",
                "licenseUrl": _CC0,
                "url": f"https://www.metmuseum.org/art/collection/search/{object_id}",
            },
        },
    }


def _parallel(
    function: Callable[[Any], Any], values: Iterable[Any], workers: int = _WORKERS
) -> list[Any]:
    items = list(values)
    if not items:
        return []
    with ThreadPoolExecutor(max_workers=min(workers, len(items))) as pool:
        return list(pool.map(function, items))


class _Collector:
    """Collect a bounded set of search results with embedded thumbnails."""

    def __init__(self) -> None:
        """Initialize empty results and a search deadline."""
        self.records: list[dict[str, Any]] = []
        self.seen: set[str] = set()
        self.failed = 0
        self.warnings: list[str] = []
        self.deadline = time.monotonic() + _SEARCH_SECONDS

    def expired(self) -> bool:
        """Return whether the search has reached its time limit."""
        if time.monotonic() >= self.deadline:
            message = "The search took too long; some results may be missing."
            if message not in self.warnings:
                self.warnings.append(message)
            return True
        return False

    @property
    def full(self) -> bool:
        """Return whether enough images have been collected."""
        return len(self.records) >= _LIMIT

    def add(self, candidates: Iterable[dict[str, Any] | None]) -> None:
        """Download thumbnails, skipping individual images that fail."""
        pending: list[dict[str, Any]] = []
        for candidate in candidates:
            if candidate is not None and candidate["item"]["id"] not in self.seen:
                self.seen.add(candidate["item"]["id"])
                pending.append(candidate)

        def load(candidate: dict[str, Any]) -> dict[str, Any] | None:
            try:
                data = _fetch(
                    candidate["thumbnail_url"], candidate["provider"], _THUMB_LIMIT
                )
                candidate["item"]["thumbnail"] = _thumbnail(data)
                return candidate
            except (ValueError, OSError, Image.DecompressionBombError):
                return None

        offset = 0
        while offset < len(pending) and not self.full and not self.expired():
            count = _LIMIT - len(self.records)
            batch = pending[offset : offset + count]
            offset += count
            for result in _parallel(load, batch):
                if result is None:
                    self.failed += 1
                else:
                    self.records.append(result)


def _wiki_category_fallback(query: str, collector: _Collector) -> bool:
    """Find images through Commons categories when full-text search is limited."""
    if any(ch in query for ch in "|:#[]{}<>"):
        return False
    base = query[0].upper() + query[1:]
    words = base.split()
    last = words[-1]
    lower = last.lower()
    if lower.endswith("y") and len(lower) > 1 and lower[-2] not in "aeiou":
        plural = last[:-1] + "ies"
    elif lower.endswith(("s", "x", "z", "ch", "sh")):
        plural = last + "es"
    else:
        plural = last + "s"
    plural_name = " ".join([*words[:-1], plural])
    names = [
        f"{plural_name} in art",
        f"{base} in art",
        plural_name,
        base,
        f"Paintings of {plural_name.lower()}",
    ]
    if lower.endswith("s") and not lower.endswith("ss"):
        singular = " ".join([*words[:-1], last[:-1]])
        names.extend([f"{singular} in art", singular])
    categories = list(dict.fromkeys("Category:" + name for name in names))
    data = _json(
        "https://commons.wikimedia.org/w/api.php?"
        + urlencode(
            {
                "action": "query",
                "format": "json",
                "formatversion": 2,
                "titles": "|".join(categories),
                "redirects": 1,
                "prop": "categoryinfo",
            }
        ),
        "wikimedia",
    )
    result = data.get("query", {})
    pages = result.get("pages", []) if isinstance(result, dict) else []
    existing = {
        page.get("title")
        for page in pages
        if isinstance(page, dict)
        and isinstance(page.get("categoryinfo"), dict)
        and page["categoryinfo"].get("files", 0)
    }
    ordered = [name for name in categories if name in existing]
    ordered.extend(
        name for name in existing if isinstance(name, str) and name not in ordered
    )
    for category in ordered[:3]:
        if collector.full or collector.expired():
            break
        files = _wiki_query(
            {
                "generator": "categorymembers",
                "gcmtitle": category,
                "gcmtype": "file",
                "gcmlimit": 50,
            },
            240,
        )
        collector.add(_wiki_candidate(page, query) for page in files)
    return True


def _search_wikimedia(query: str, collector: _Collector) -> None:
    errors: list[ValueError] = []
    successes = 0

    def run(expression: str) -> list[dict[str, Any]] | ValueError:
        try:
            return _wiki_query(
                {
                    "generator": "search",
                    "gsrsearch": expression,
                    "gsrnamespace": 6,
                    "gsrlimit": 50,
                },
                240,
            )
        except ValueError as error:
            return error

    def consume(result: list[dict[str, Any]] | ValueError) -> None:
        nonlocal successes
        if isinstance(result, ValueError):
            errors.append(result)
            return
        successes += 1
        collector.add(_wiki_candidate(page, query) for page in result)

    consume(run(query))
    # Search common public-domain and CC0 groups when the general search is insufficient.
    targeted = [
        f"{query} hastemplate:Cc-zero",
        f"{query} hastemplate:PD-old",
        f"{query} hastemplate:PD-USGov",
        f"{query} hastemplate:PD-shape",
    ]
    for start in range(0, len(targeted), 2):
        if collector.full or collector.expired():
            break
        if any(
            "too busy" in str(error).lower()
            or "too many requests" in str(error).lower()
            or "HTTP 403" in str(error)
            for error in errors
        ):
            break
        group = targeted[start : start + 2]
        results = _parallel(run, group)
        for result in results:
            consume(result)
    if (
        not collector.full
        and not collector.expired()
        and (errors or len(collector.records) < _LIMIT // 2)
    ):
        try:
            if _wiki_category_fallback(query, collector):
                successes += 1
        except ValueError as error:
            errors.append(error)
    if not successes and errors:
        raise errors[0]
    if errors and not collector.full:
        collector.warnings.append(
            f"Some Wikimedia Commons searches failed. {errors[0]}"
        )


def _search_met(query: str, collector: _Collector) -> None:
    base = "https://collectionapi.metmuseum.org/public/collection"
    params = {"q": query, "hasImages": "true", "offset": 0, "limit": 48}
    data = _json(base + "/v1.1/search?" + urlencode(params), "met")
    ids = data.get("objectIDs") or []
    if not isinstance(ids, list):
        raise ValueError("The Metropolitan Museum of Art returned an invalid response.")
    ids = [
        value
        for value in ids[:48]
        if isinstance(value, int) and not isinstance(value, bool) and value > 0
    ]

    stopped = threading.Event()

    def load(object_id: int) -> dict[str, Any] | ValueError:
        with _LOCK:
            cached = _MET_CACHE.get(object_id)
            ttl = 120 if cached and cached[1]["result"]["warnings"] else _CACHE_SECONDS
        if cached and time.monotonic() - cached[0] < ttl:
            return copy.deepcopy(cached[1])
        if stopped.is_set():
            return ValueError(
                "The Metropolitan Museum of Art is temporarily limiting requests. Try again later."
            )
        try:
            obj = _json(f"{base}/v1/objects/{object_id}", "met")
        except ValueError as error:
            if "HTTP 403" in str(error) or "too many requests" in str(error):
                stopped.set()
            return error
        fields = (
            "objectID",
            "isPublicDomain",
            "primaryImage",
            "primaryImageSmall",
            "title",
            "tags",
            "artistDisplayName",
        )
        compact = {key: obj.get(key) for key in fields}
        with _LOCK:
            _remember(_MET_CACHE, object_id, (time.monotonic(), compact), 300)
        return copy.deepcopy(compact)

    errors: list[ValueError] = []
    successes = 0
    start = 0
    while start < len(ids):
        if collector.full or collector.expired():
            break
        count = min(12, max(4, _LIMIT - len(collector.records)))
        objects = _parallel(load, ids[start : start + count], workers=2)
        start += count
        candidates = []
        blocked = False
        for obj in objects:
            if isinstance(obj, ValueError):
                errors.append(obj)
                if "HTTP 403" in str(obj) or "too many requests" in str(obj):
                    blocked = True
            else:
                successes += 1
                candidates.append(_met_candidate(obj, query))
        collector.add(candidates)
        if blocked:
            break
    if errors and not successes:
        raise errors[0]
    if errors:
        collector.warnings.append(
            f"Some Met artwork details could not be loaded. {errors[0]}"
        )


def _remember(cache: OrderedDict[Any, Any], key: Any, value: Any, maximum: int) -> None:
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > maximum:
        cache.popitem(last=False)


def search(body: dict[str, Any]) -> dict[str, Any]:
    """Search Wikimedia Commons or The Met for public-domain and CC0 images."""
    if not isinstance(body, dict):
        raise ValueError("Enter an image provider and a search term.")
    provider = body.get("provider")
    query = body.get("query")
    if not isinstance(provider, str) or provider not in _PROVIDER_HOSTS:
        raise ValueError("Choose Wikimedia Commons or The Met to search for images.")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Enter a search term to find images.")
    query = " ".join(query.split())
    if len(query) > 200:
        raise ValueError("Use a search term of 200 characters or fewer.")
    key = (provider, query.casefold())
    with _LOCK:
        cached = _SEARCH_CACHE.get(key)
        if cached and time.monotonic() - cached[0] < _CACHE_SECONDS:
            _SEARCH_CACHE.move_to_end(key)
            for record in cached[1]["records"]:
                _remember(_ONLINE, record["item"]["id"], record, 600)
            return copy.deepcopy(cached[1]["result"])
        if cached:
            del _SEARCH_CACHE[key]

    collector = _Collector()
    try:
        if provider == "wikimedia":
            _search_wikimedia(query, collector)
        else:
            _search_met(query, collector)
    except (TypeError, KeyError, AttributeError) as error:
        raise ValueError(
            f"{_PROVIDER_NAMES[provider]} returned an invalid response."
        ) from error
    if collector.failed:
        if not collector.records:
            raise ValueError(
                f"Could not download image previews from {_PROVIDER_NAMES[provider]}. Try again later."
            )
        collector.warnings.append(
            f"Skipped {collector.failed} image preview(s) that could not be downloaded."
        )
    result = {
        "items": [record["item"] for record in collector.records],
        "warnings": collector.warnings,
    }
    with _LOCK:
        for record in collector.records:
            _remember(_ONLINE, record["item"]["id"], copy.deepcopy(record), 600)
        # Cache partial results briefly to reduce repeated requests to providers.
        if not collector.warnings or collector.records:
            _remember(
                _SEARCH_CACHE,
                key,
                (
                    time.monotonic(),
                    {
                        "records": copy.deepcopy(collector.records),
                        "result": copy.deepcopy(result),
                    },
                ),
                64,
            )
    return copy.deepcopy(result)


def _online_asset(record: dict[str, Any]) -> dict[str, Any]:
    provider = record["provider"]
    item = record["item"]
    if provider == "wikimedia":
        pages = _wiki_query({"pageids": record["pageid"]}, 1920)
        page = next((p for p in pages if p.get("pageid") == record["pageid"]), None)
        if page is None:
            raise ValueError("This image is no longer available on Wikimedia Commons.")
        current = _wiki_candidate(page, item["tags"][0])
        if current is None:
            raise ValueError(
                "This image is no longer marked as public domain or CC0 on Wikimedia Commons."
            )
        data = _fetch(current["thumbnail_url"], provider, _IMAGE_LIMIT)
        asset = _import(data)
    else:
        # The search already verified that this Met object is public domain.
        current = record
        primary = record["image_url"]
        small = current["thumbnail_url"]
        try:
            asset = _import(_fetch(primary, provider, _IMAGE_LIMIT))
        except ValueError:
            if small == primary:
                raise
            asset = _import(_fetch(small, provider, _IMAGE_LIMIT))
            asset["warnings"].append(
                "The full-size image could not be downloaded; a smaller version was used."
            )
    asset["name"] = current["item"]["name"]
    asset["attribution"] = current["item"]["attribution"]
    return asset


def get_image(body: dict[str, Any]) -> dict[str, Any]:
    """Return a bundled or previously searched online image as an editor asset."""
    if (
        not isinstance(body, dict)
        or not isinstance(body.get("id"), str)
        or not body["id"]
    ):
        raise ValueError("Choose an image to add.")
    identifier = body["id"]
    bundled = _catalog()
    if identifier in bundled["files"]:
        item = bundled["index"][identifier]
        try:
            data = _bundled_read(bundled["files"][identifier])
        except OSError as error:
            raise ValueError("Could not read this bundled image.") from error
        asset = artwork.import_artwork(
            identifier + ".svg", base64.b64encode(data).decode("ascii")
        )
        asset["name"] = item["name"]
        asset["attribution"] = copy.deepcopy(item["attribution"])
        return asset
    with _LOCK:
        record = _ONLINE.get(identifier)
        cached = _ASSET_CACHE.get(identifier)
        if cached is not None:
            _ASSET_CACHE.move_to_end(identifier)
            return copy.deepcopy(cached)
    if record is None:
        raise ValueError("This image is unavailable. Search for it again and retry.")
    try:
        asset = _online_asset(copy.deepcopy(record))
    except (TypeError, KeyError, AttributeError, OSError) as error:
        raise ValueError(
            "Could not load this online image. Try another image."
        ) from error
    with _LOCK:
        _remember(_ASSET_CACHE, identifier, copy.deepcopy(asset), 12)
    return asset
