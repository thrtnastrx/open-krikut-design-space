"""Loopback web server for the sticker editor."""

import hashlib
import io
import json
import secrets
import socket
import tempfile
import threading
import time
import uuid
import zipfile
from collections import OrderedDict
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

from PIL import Image

from .. import macos_bluetooth
from ..arguments import ArgumentParser
from ..commands.logging import EventLog
from ..commands.status import structured_status
from ..configuration import PrinterConfig, load_printer, save_printer
from ..discovery import discover_printers
from ..exporter import export
from ..jobs import JOB_STATES, submit
from ..models import JsonObject
from ..paths import PLACEMENT_PROFILE, PRINTER_CONFIG, ROOT
from ..plt import read_paths
from ..sheets import MAX_COPIES, PrintSheet
from ..simulation import PlaybackClock, simulate
from ..status import describe_alerts, read_status
from ..transport import Client, resolve_rfcomm_channel
from ..version import VERSION, releases
from . import macos_tools
from .artwork import (
    data_url,
    import_artwork,
    number,
    open_raster,
    parse_data_url,
    project_name,
    settings,
    validate_project,
)
from .background import remove_background, unavailable_reason

STATIC = Path(__file__).with_name("static")
# Projects embed their images. A draft with several full-size photos can exceed
# 80 MiB, so the local editor accepts requests up to 128 MiB.
MAX_BODY = 128 * 1024 * 1024
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/editor.js": ("editor.js", "text/javascript; charset=utf-8"),
    "/background.js": ("background.js", "text/javascript; charset=utf-8"),
    "/macos.js": ("macos.js", "text/javascript; charset=utf-8"),
    "/design.js": ("design.js", "text/javascript; charset=utf-8"),
    "/layers.js": ("layers.js", "text/javascript; charset=utf-8"),
    "/tabs.js": ("tabs.js", "text/javascript; charset=utf-8"),
    "/artwork-design.js": ("artwork-design.js", "text/javascript; charset=utf-8"),
    "/design-tools.js": ("design-tools.js", "text/javascript; charset=utf-8"),
    "/templates.js": ("templates.js", "text/javascript; charset=utf-8"),
    "/box-corner.js": ("box-corner.js", "text/javascript; charset=utf-8"),
    "/free-images.js": ("free-images.js", "text/javascript; charset=utf-8"),
    "/photo-library.js": ("photo-library.js", "text/javascript; charset=utf-8"),
    "/settings.js": ("settings.js", "text/javascript; charset=utf-8"),
    "/fonts.js": ("fonts.js", "text/javascript; charset=utf-8"),
    "/design-ui.js": ("design-ui.js", "text/javascript; charset=utf-8"),
    "/version.js": ("version.js", "text/javascript; charset=utf-8"),
    "/editor.css": ("editor.css", "text/css; charset=utf-8"),
    "/logo.svg": ("logo.svg", "image/svg+xml"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
    "/favicon.png": ("favicon.png", "image/png"),
    "/favicon.ico": ("favicon.png", "image/png"),
}


class Conflict(ValueError):
    """The requested operation conflicts with existing state."""


@contextmanager
def connect(
    address: str, timeout: float = 15
) -> Generator[tuple[Client, int], None, None]:
    """Open a printer connection using the platform's Bluetooth backend."""
    if macos_bluetooth.bluetooth_platform():
        connection: Any = macos_bluetooth.MacRFCOMMConnection()
    elif hasattr(socket, "AF_BLUETOOTH") and hasattr(socket, "BTPROTO_RFCOMM"):
        connection = socket.socket(
            socket.AF_BLUETOOTH,
            socket.SOCK_STREAM,
            socket.BTPROTO_RFCOMM,
        )
    else:
        raise ValueError(
            "Printing requires macOS or Linux with Bluetooth support. "
            "Editing and exporting work on this system."
        )
    with connection:
        channel = resolve_rfcomm_channel(address, timeout=timeout)
        connection.settimeout(timeout)
        connection.connect((address, channel))
        client = Client(connection, timeout)
        client.handshake()
        yield client, channel


class Editor:
    """Editor storage, rendering, and exclusive printer operations."""

    def __init__(
        self,
        storage: Path,
        printer_config: Path = PRINTER_CONFIG,
        *,
        allow_printing: bool = True,
    ) -> None:
        """Create an editor without contacting the printer."""
        self.storage = storage
        self.printer_config = printer_config
        self.allow_printing = allow_printing
        self.token = secrets.token_urlsafe(32)
        self.render_lock = threading.Lock()
        self.storage_lock = threading.Lock()
        self.device_lock = threading.Lock()
        self.state_lock = threading.RLock()
        self.cache: OrderedDict[str, JsonObject] = OrderedDict()
        self.prepared: OrderedDict[str, JsonObject] = OrderedDict()
        self.discovered: dict[str, str] = {}
        self.job: JsonObject | None = None

    def project_path(self, name: str) -> Path:
        """Map a project name to a safe local filename."""
        digest = hashlib.sha256(name.encode("utf-8")).hexdigest()
        return self.storage / "projects" / f"{digest}.json"

    def list_projects(self) -> list[JsonObject]:
        """List saved editor projects, newest first."""
        result = []
        directory = self.storage / "projects"
        if directory.exists():
            for path in directory.glob("*.json"):
                try:
                    value = json.loads(path.read_text(encoding="utf-8"))
                    result.append(
                        {
                            "name": value["name"],
                            "objects": len(value["objects"]),
                            "modified": path.stat().st_mtime,
                        }
                    )
                except (OSError, ValueError, KeyError, TypeError):
                    continue
        return sorted(result, key=lambda item: item["modified"], reverse=True)

    def save_project(self, body: JsonObject) -> JsonObject:
        """Save a project atomically, requiring consent to overwrite another one."""
        project = validate_project(body.get("project"))
        name = project_name(project["name"])
        project["name"] = name
        path = self.project_path(name)
        with self.storage_lock:
            if path.exists() and body.get("overwrite") is not True:
                raise Conflict(f'A project named "{name}" already exists.')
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

    def render(self, body: JsonObject) -> JsonObject:
        """Generate and cache the printer files for a transparent sheet image."""
        options = settings(body.get("settings"))
        mime, data = parse_data_url(body.get("artwork"), 40 * 1024 * 1024)
        if mime != "image/png":
            raise ValueError("Sheet artwork must be a PNG")
        image = open_raster(data)
        if abs(image.width / image.height / (96 / 170) - 1) > 0.005:
            raise ValueError("Sheet artwork must use the 96:170 canvas")
        key = hashlib.sha256(
            data + json.dumps(options, sort_keys=True).encode()
        ).hexdigest()
        with self.render_lock:
            if key in self.cache:
                self.cache.move_to_end(key)
                return self.cache[key]
            profile = json.loads(PLACEMENT_PROFILE.read_text())
            with tempfile.TemporaryDirectory(prefix="crycut-editor-") as directory:
                root = Path(directory)
                source = root / "design.png"
                source.write_bytes(data)
                output = root / "sheet"
                export(
                    source,
                    output,
                    profile,
                    options["background"],
                    border=options["border"],
                    border_color=options["borderColor"],
                    **(
                        {"interior_cuts": True}
                        if options.get("interiorCuts", False)
                        else {}
                    ),
                )
                sheet = PrintSheet.load(output)
                # Return cut paths in design coordinates for the interactive overlay.
                paths = []
                cx, cy = profile["cutter_Y_from_x"], profile["cutter_X_from_y"]
                for path in read_paths(sheet.cut, profile):
                    paths.append(
                        [
                            [
                                round((y - cx["offset"]) / cx["scale"], 3),
                                round((x - cy["offset"]) / cy["scale"], 3),
                            ]
                            for x, y in path
                        ]
                    )
                result: JsonObject = {
                    "sheet": sheet,
                    "preview": (output / "preview.png").read_bytes(),
                    "paths": paths,
                    "files": {
                        name: (output / name).read_bytes()
                        for name in (
                            "design.png",
                            "sheet-print.jpg",
                            "sheet-cut.plt",
                            "preview.png",
                            "export.json",
                        )
                    },
                }
            self.cache[key] = result
            while len(self.cache) > 3:
                self.cache.popitem(last=False)
            return result

    def printer_info(self) -> JsonObject:
        """Return saved printer information without connecting."""
        try:
            config = load_printer(self.printer_config)
        except ValueError as error:
            return {"configured": False, "error": str(error)}
        return {
            "configured": True,
            "name": config.name,
            "address": config.address,
            "ribbon_capacity": config.ribbon_capacity,
        }

    @contextmanager
    def device(self) -> Generator[None, None, None]:
        """Prevent concurrent Bluetooth operations."""
        if not self.device_lock.acquire(blocking=False):
            raise Conflict("The printer is busy with another operation.")
        try:
            yield
        finally:
            self.device_lock.release()

    def status(self) -> JsonObject:
        """Read printer status."""
        with self.device():
            config = load_printer(self.printer_config)
            with connect(config.address) as (client, channel):
                status = read_status(client, config.address, config.name)
                status["ribbon_capacity"] = config.ribbon_capacity
                status["rfcomm_channel"] = channel
            return structured_status(status)

    def discover(self) -> JsonObject:
        """Find nearby and paired printers."""
        with self.device():
            printers = discover_printers(6)
            self.discovered = {p.address: p.name for p in printers}
            return {
                "printers": [{"address": p.address, "name": p.name} for p in printers]
            }

    def select_printer(self, body: JsonObject) -> JsonObject:
        """Verify and save a discovered printer."""
        address = body.get("address")
        if not isinstance(address, str) or address not in self.discovered:
            raise ValueError("Select a printer from the discovery results.")
        with self.device():
            with connect(address) as (client, _):
                read_status(client, address, self.discovered[address])
            capacity = 36
            try:
                previous = load_printer(self.printer_config)
                if previous.address.upper() == address.upper():
                    capacity = previous.ribbon_capacity or 36
            except ValueError:
                pass
            save_printer(
                self.printer_config,
                PrinterConfig(address, self.discovered[address], capacity),
            )
        return self.printer_info()

    def prepare(self, body: JsonObject) -> JsonObject:
        """Create a single-use confirmation for an exact rendered sheet."""
        copies = body.get("copies", 1)
        if type(copies) is not int or not 1 <= copies <= MAX_COPIES:
            raise ValueError(f"Copies must be between 1 and {MAX_COPIES}")
        simulated = body.get("simulated") is True
        if not simulated and not self.allow_printing:
            raise ValueError("Physical printing is disabled for this editor session.")
        printer = (
            {"configured": True, "name": "Simulated printer", "address": ""}
            if simulated
            else self.printer_info()
        )
        if not printer["configured"]:
            raise ValueError("No printer configured. Find a printer first.")
        rendered = self.render(body)
        sheet: PrintSheet = rendered["sheet"]
        token = secrets.token_urlsafe(24)
        with self.state_lock:
            self.prepared[token] = {
                "sheet": sheet,
                "copies": copies,
                "simulated": simulated,
                "printer": printer,
                "created": time.monotonic(),
            }
            while len(self.prepared) > 5:
                self.prepared.popitem(last=False)
        return {
            "token": token,
            "interiorCuts": bool(settings(body.get("settings")).get("interiorCuts")),
            "preview": data_url("image/png", rendered["preview"]),
            "copies": copies,
            "cuts": sheet.cut_count,
            "seconds": round(sheet.estimate_seconds),
            "printer": printer,
            "simulated": simulated,
        }

    def start_print(self, body: JsonObject) -> JsonObject:
        """Start a confirmed job once."""
        if body.get("confirmed") is not True:
            raise ValueError("Confirm the print-and-cut job before sending.")
        token = body.get("token")
        if not isinstance(token, str):
            raise ValueError("Missing print confirmation.")
        with self.state_lock:
            prepared = self.prepared.get(token)
            if prepared is None:
                raise Conflict(
                    "This print confirmation has expired or was already used."
                )
            if time.monotonic() - prepared["created"] > 600:
                del self.prepared[token]
                raise Conflict(
                    "Print confirmation expired. Open the print dialog again."
                )
            simulated = prepared["simulated"]
            if not simulated:
                if not self.allow_printing:
                    raise ValueError(
                        "Physical printing is disabled for this editor session."
                    )
                current = self.printer_info()
                if current.get("address") != prepared["printer"].get("address"):
                    raise Conflict(
                        "The selected printer changed. Confirm the job again."
                    )
            if not self.device_lock.acquire(blocking=False):
                raise Conflict("The printer is busy with another operation.")
            del self.prepared[token]
            job: JsonObject = {
                "id": uuid.uuid4().hex,
                "active": True,
                "simulated": simulated,
                "state": "running",
                "message": "Connecting to printer…",
                "progress": 0,
                "copies": prepared["copies"],
                "alerts": [],
                "printer_job": None,
            }
            self.job = job
        thread = threading.Thread(
            target=self._run_job, args=(prepared, job), daemon=False
        )
        try:
            thread.start()
        except RuntimeError:
            self.device_lock.release()
            job.update(active=False, state="failed", message="Could not start the job.")
            raise
        return self.job_status()

    def job_status(self) -> JsonObject:
        """Return a snapshot of the current or most recent job."""
        with self.state_lock:
            return {"job": dict(self.job) if self.job is not None else None}

    def _run_job(self, prepared: JsonObject, job: JsonObject) -> None:
        log: EventLog | None = None
        client: Client | None = None
        submitting = False
        sheet: PrintSheet = prepared["sheet"]
        copies: int = prepared["copies"]

        def emit(event: str, **details: Any) -> None:
            nonlocal submitting
            if log is not None:
                log.write(
                    {"time": datetime.now(UTC).isoformat(), "event": event, **details}
                )
            with self.state_lock:
                if event == "connecting":
                    job["message"] = "Connecting to printer…"
                elif event == "connected":
                    job["message"] = "Connected to printer"
                elif event == "submitting":
                    submitting = True
                    job["message"] = "Submitting job…"
                elif event == "accepted":
                    job["printer_job"] = details.get("job_id")
                    job["message"] = "Printer accepted the job"
                elif event == "upload":
                    total = max(1, int(details.get("total", 1)))
                    sent = int(details.get("sent", 0))
                    job["message"] = f"Uploading {sent} of {total}"
                    job["progress"] = round(10 * sent / total)
                elif event == "uploaded":
                    job["message"] = "Upload complete"
                    job["progress"] = 10
                elif event == "cartridge_warning":
                    remaining = details.get("prints_left")
                    job["alerts"] = [
                        "Could not read the remaining cartridge count."
                        if remaining is None
                        else f"Cartridge has {remaining} prints left."
                    ]
                elif event == "progress":
                    stage = str(details.get("stage", "Working"))
                    copy = max(1, int(details.get("copy_number") or 1))
                    message = stage
                    if copies > 1:
                        message += f" — sheet {copy} of {copies}"
                    if details.get("substate") == 3030:
                        message += (
                            f" ({details.get('cutting_progress') or 0}"
                            f" of {details.get('cut_contours') or sheet.cut_count})"
                        )
                    job["message"] = message
                    estimate = details.get("estimated_sheet_seconds")
                    remaining_seconds = details.get("estimated_remaining_seconds")
                    if (
                        isinstance(estimate, (int, float))
                        and estimate > 0
                        and isinstance(remaining_seconds, (int, float))
                    ):
                        fraction = (
                            copy - 1 + 1 - remaining_seconds / estimate
                        ) / copies
                        job["progress"] = max(
                            job["progress"], min(99, round(10 + 89 * fraction))
                        )
                    alerts = describe_alerts(details.get("alerts_raw", ":0:0"))
                    if alerts:
                        job["alerts"] = alerts
                    elif details.get("alerts_raw") == ":0:0":
                        job["alerts"] = []
                elif event == "job":
                    state = details.get("job-state")
                    job["message"] = (
                        JOB_STATES.get(state, "Unknown")
                        if isinstance(state, int)
                        else "Unknown"
                    )

        try:
            if prepared["simulated"]:
                simulate(
                    sheet,
                    emit,
                    clock=PlaybackClock(speed=30),
                    copies=copies,
                    interval=2,
                )
                result: JsonObject = {"job-state": 9}
            else:
                directory = self.storage / "logs"
                directory.mkdir(parents=True, exist_ok=True)
                log = EventLog(directory / f"print-{job['id']}.jsonl")
                with connect(prepared["printer"]["address"]) as (client, _):
                    emit("connected")
                    result = submit(client, sheet, emit, copies=copies, interval=2)
            state = result.get("job-state")
            with self.state_lock:
                if state == 9:
                    job.update(
                        state="completed",
                        message="Simulation completed."
                        if prepared["simulated"]
                        else "Printer reported that printing and cutting completed.",
                        progress=100,
                    )
                else:
                    label = (
                        JOB_STATES.get(state, "Unknown")
                        if isinstance(state, int)
                        else "Unknown"
                    )
                    job.update(
                        state="failed",
                        message=f"Job ended with status: {label}. "
                        "Check the printer before sending another job.",
                    )
        except Exception as error:
            # Record every worker failure so the browser never waits indefinitely.
            with self.state_lock:
                message = str(error) or type(error).__name__
                if submitting:
                    message += (
                        ". The job may still be on the printer. "
                        "Check the printer before sending another job."
                    )
                job.update(state="failed", message=message)
            if log is not None:
                log.write({"event": "stopped", "detail": str(error)})
        finally:
            try:
                if log is not None:
                    try:
                        if client is not None:
                            log.save_protocol(client.events)
                    finally:
                        log.close()
            finally:
                with self.state_lock:
                    job["active"] = False
                self.device_lock.release()


class Handler(BaseHTTPRequestHandler):
    """Serve the editor and its authenticated local API."""

    def log_message(self, format: str, *args: Any) -> None:
        """Keep routine requests out of the terminal."""

    def _send(
        self,
        status: int,
        content: bytes,
        mime: str,
        *,
        filename: str | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; "
            "style-src 'self' 'unsafe-inline'; script-src 'self'; "
            "connect-src 'self'; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'none'",
        )
        if filename:
            self.send_header(
                "Content-Disposition", f'attachment; filename="{filename}"'
            )
        self.end_headers()
        self.wfile.write(content)

    def _json(self, status: int, value: Any) -> None:
        self._send(status, json.dumps(value).encode("utf-8"), "application/json")

    def _host_ok(self) -> bool:
        port = cast(EditorServer, self.server).server_address[1]
        return self.headers.get("Host") in (
            f"127.0.0.1:{port}",
            f"localhost:{port}",
        )

    def _authorized(self) -> bool:
        if not self._host_ok():
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin != f"http://{self.headers.get('Host')}":
            return False
        supplied = self.headers.get("X-Crycut-Token", "")
        return secrets.compare_digest(
            supplied, cast(EditorServer, self.server).editor.token
        )

    def do_GET(self) -> None:
        """Serve static files or read API state."""
        if not self._host_ok():
            self._json(403, {"error": "Invalid host"})
            return
        path = urlsplit(self.path).path
        editor = cast(EditorServer, self.server).editor
        if path in STATIC_FILES:
            name, mime = STATIC_FILES[path]
            content = (STATIC / name).read_bytes()
            if path == "/":
                content = content.replace(b"__CRYCUT_TOKEN__", editor.token.encode())
                content = content.replace(b"__APP_VERSION__", VERSION.encode())
                from . import settings as editor_settings

                try:
                    theme = str(editor_settings.load(editor.storage)["theme"])
                except (ValueError, OSError):
                    theme = "default"
                content = content.replace(b"__APP_THEME__", theme.encode())
            self._send(200, content, mime)
            return
        if path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
            return
        if not self._authorized():
            self._json(403, {"error": "Unauthorized request"})
            return
        if path == "/api/projects":
            self._json(200, {"projects": editor.list_projects()})
        elif path == "/api/printer":
            self._json(
                200,
                {
                    **editor.printer_info(),
                    "printing_enabled": editor.allow_printing,
                },
            )
        elif path == "/api/job":
            self._json(200, editor.job_status())
        elif path == "/api/version":
            self._json(200, {"version": VERSION, "releases": releases()})
        elif path == "/api/settings":
            from . import settings as editor_settings

            try:
                value = editor_settings.load(editor.storage)
            except (ValueError, OSError) as error:
                self._json(400, {"error": str(error)})
            else:
                self._json(
                    200,
                    {
                        "settings": value,
                        "builtins": editor_settings.builtin_repositories(),
                    },
                )
        elif path == "/api/images/licenses":
            from .image_repositories import licenses

            try:
                value = licenses(editor.storage)
            except (ValueError, OSError) as error:
                self._json(400, {"error": str(error)})
            else:
                self._json(200, value)
        elif path in ("/api/templates/library", "/api/templates/library/licenses"):
            from . import template_library

            try:
                value = (
                    template_library.catalog()
                    if path == "/api/templates/library"
                    else template_library.licenses()
                )
            except (ValueError, OSError) as error:
                self._json(400, {"error": str(error)})
            else:
                self._json(200, value)
        elif path == "/api/templates":
            from .templates import list_templates

            with editor.storage_lock:
                self._json(200, list_templates(editor.storage))
        elif path == "/api/capabilities":
            self._json(200, {"macos": macos_tools.available()})
        elif path == "/api/fonts":
            self._json(200, {"fonts": macos_tools.fonts()})
        elif path == "/api/background":
            reason = unavailable_reason()
            self._json(200, {"automatic": reason is None, "message": reason})
        else:
            self._json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        """Handle editor actions."""
        if not self._authorized():
            self.close_connection = True
            self._json(403, {"error": "Unauthorized request"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_BODY:
                self.close_connection = True
                raise ValueError("Request is empty or too large")
            if self.headers.get_content_type() != "application/json":
                self.close_connection = True
                raise ValueError("Expected a JSON request")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            self._action(urlsplit(self.path).path, body)
        except Conflict as error:
            self._json(409, {"error": str(error)})
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except (ValueError, OSError, RuntimeError, KeyError, TypeError) as error:
            self._json(400, {"error": str(error) or type(error).__name__})

    def _action(self, path: str, body: JsonObject) -> None:
        editor = cast(EditorServer, self.server).editor
        if path == "/api/settings":
            from . import settings as editor_settings

            self._json(200, {"settings": editor_settings.update(editor.storage, body)})
        elif path == "/api/images/browse":
            from .image_repositories import browse

            self._json(200, browse(editor.storage, body))
        elif path == "/api/images/get":
            from .image_repositories import get_image

            self._json(200, {"asset": get_image(editor.storage, body)})
        elif path == "/api/templates/library/get":
            from .template_library import get_templates

            self._json(200, get_templates(body))
        elif path in (
            "/api/templates/save",
            "/api/templates/open",
            "/api/templates/delete",
        ):
            from .templates import template_action

            with editor.storage_lock:
                result = template_action(editor.storage, path.rsplit("/", 1)[1], body)
            self._json(200, result)
        elif path == "/api/design/merge":
            from .design import merge

            self._json(200, merge(body))
        elif path == "/api/design/colors":
            from .design import separate_colors

            self._json(200, separate_colors(body))
        elif path == "/api/import":
            asset = import_artwork(body.get("name"), body.get("data"), body.get("page"))
            if body.get("saveToLibrary") is True and "src" in asset:
                from . import photo_library

                name = body.get("libraryName")
                if not isinstance(name, str) or not name.strip():
                    name = Path(str(body.get("name"))).stem or "Image"
                try:
                    photo_library.add(editor.storage, asset, name)
                except (ValueError, OSError, RuntimeError) as error:
                    asset = {
                        **asset,
                        "libraryWarning": f"Could not save this image to My photos: {error}",
                    }
            self._json(200, asset)
        elif path == "/api/photos/browse":
            from . import photo_library

            self._json(200, photo_library.browse(editor.storage, body))
        elif path == "/api/photos/known":
            from . import photo_library

            self._json(200, photo_library.known(editor.storage))
        elif path == "/api/photos/migrate":
            from . import photo_library

            identifier = photo_library.add(
                editor.storage, body.get("asset"), body.get("name"), explicit=False
            )
            self._json(200, {"id": identifier})
        elif path == "/api/photos/get":
            from . import photo_library

            self._json(200, photo_library.get(editor.storage, body.get("id")))
        elif path == "/api/photos/remove":
            from . import photo_library

            self._json(200, photo_library.remove(editor.storage, body.get("id")))
        elif path == "/api/photos/save-edited":
            from . import photo_library

            self._json(200, photo_library.save_edited(editor.storage, body))
        elif path == "/api/photos/rename":
            from . import photo_library

            self._json(
                200,
                photo_library.rename(editor.storage, body.get("id"), body.get("name")),
            )
        elif path == "/api/effects":
            self._json(200, macos_tools.effects(body))
        elif path == "/api/qr":
            self._json(200, macos_tools.qr(body))
        elif path == "/api/ocr":
            self._json(200, macos_tools.recognize(body))
        elif path == "/api/native":
            from ..macos_bundle import native_request

            self._json(200, native_request(body))
        elif path == "/api/background":
            self._json(200, remove_background(body.get("image")))
        elif path == "/api/projects/save":
            self._json(200, editor.save_project(body))
        elif path == "/api/projects/open":
            name = project_name(body.get("name"))
            with editor.storage_lock:
                file = editor.project_path(name)
                if not file.is_file():
                    raise ValueError("Saved project not found")
                project = json.loads(file.read_text(encoding="utf-8"))
            self._json(200, {"project": validate_project(project)})
        elif path == "/api/projects/validate":
            self._json(200, {"project": validate_project(body.get("project"))})
        elif path == "/api/projects/delete":
            name = project_name(body.get("name"))
            with editor.storage_lock:
                from . import photo_library

                file = editor.project_path(name)
                photo_library.preserve_file(editor.storage, file)
                file.unlink(missing_ok=True)
            self._json(200, {"deleted": name})
        elif path == "/api/preview":
            rendered = editor.render(body)
            sheet: PrintSheet = rendered["sheet"]
            self._json(
                200,
                {
                    "paths": rendered["paths"],
                    "cuts": sheet.cut_count,
                    "seconds": round(sheet.estimate_seconds),
                    "preview": data_url("image/png", rendered["preview"]),
                },
            )
        elif path == "/api/export":
            kind = body.get("kind")
            rendered = editor.render(body)
            files: dict[str, bytes] = rendered["files"]
            if kind == "zip":
                output = io.BytesIO()
                with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
                    for name, content in files.items():
                        archive.writestr(name, content)
                    if "project" in body:
                        project = validate_project(body["project"])
                        archive.writestr(
                            "project.crycut.json",
                            json.dumps(project, ensure_ascii=False),
                        )
                self._send(
                    200,
                    output.getvalue(),
                    "application/zip",
                    filename="sticker-sheet.zip",
                )
            elif kind == "png":
                self._send(
                    200, files["preview.png"], "image/png", filename="preview.png"
                )
            elif kind == "jpg":
                self._send(
                    200,
                    files["sheet-print.jpg"],
                    "image/jpeg",
                    filename="sheet-print.jpg",
                )
            elif kind == "plt":
                self._send(
                    200,
                    files["sheet-cut.plt"],
                    "application/octet-stream",
                    filename="sheet-cut.plt",
                )
            elif kind == "pdf":
                output = io.BytesIO()
                with Image.open(io.BytesIO(files["sheet-print.jpg"])) as image:
                    image.convert("RGB").save(
                        output, format="PDF", resolution=1200 / (96 / 25.4)
                    )
                self._send(
                    200,
                    output.getvalue(),
                    "application/pdf",
                    filename="sheet-print.pdf",
                )
            else:
                raise ValueError("Unknown export format")
        elif path == "/api/printer/status":
            self._json(200, editor.status())
        elif path == "/api/printer/discover":
            self._json(200, editor.discover())
        elif path == "/api/printer/select":
            self._json(200, editor.select_printer(body))
        elif path == "/api/print/prepare":
            self._json(200, editor.prepare(body))
        elif path == "/api/print/start":
            self._json(200, editor.start_print(body))
        else:
            self._json(404, {"error": "Not found"})


class EditorServer(ThreadingHTTPServer):
    """HTTP server holding one editor instance."""

    daemon_threads = True

    def __init__(self, port: int, editor: Editor) -> None:
        """Bind only to the local loopback interface."""
        self.editor = editor
        super().__init__(("127.0.0.1", port), Handler)


def main(argv: list[str] | None = None) -> int:
    """Run the local sticker editor."""
    parser = ArgumentParser(
        prog="open-krikut editor", description="Open the local offline sticker editor."
    )
    parser.add_argument(
        "--port", type=int, default=8788, help="Local port (default: 8788)"
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=ROOT / "editor-data",
        help="Directory for saved projects and print logs",
    )
    parser.add_argument(
        "--disable-printing",
        action="store_true",
        help="Disable physical print jobs; editing and simulation remain available",
    )
    args = parser.parse_args(argv)
    try:
        port = int(number(args.port, "Port", 0, 65535))
        editor = Editor(args.data_dir, allow_printing=not args.disable_printing)
        server = EditorServer(port, editor)
    except (ValueError, OSError) as error:
        parser.exit(1, f"Cannot start editor: {error}\n")
    print(
        f"Open Krikut Design Space: http://127.0.0.1:{server.server_address[1]}/",
        flush=True,
    )
    print("Press Ctrl+C to stop.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
