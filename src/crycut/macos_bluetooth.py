"""Classic Bluetooth through a separate native macOS helper process."""

import hashlib
import json
import os
import re
import select
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import TracebackType
from typing import Any

_HEADER = struct.Struct("!cI")
_MAX_FRAME = 1024 * 1024
_build_lock = threading.Lock()
_SOURCE = Path(__file__).with_name("macos_bluetooth_helper.m")


def bluetooth_platform() -> bool:
    """Return whether the native macOS Bluetooth backend should be used."""
    return sys.platform == "darwin"


def _normalize(address: str) -> str:
    normalized = address.replace("-", ":").upper()
    if not re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", normalized):
        raise ValueError("Use a Bluetooth address such as AA:BB:CC:DD:EE:FF")
    return normalized


def _helper() -> Path:
    """Build the native helper once per source version and return its cached path."""
    bundled = os.environ.get("CRYCUT_BUNDLED_HELPERS")
    if bundled and (Path(bundled) / "crycut-bluetooth").is_file():
        return Path(bundled) / "crycut-bluetooth"
    try:
        source = _SOURCE.read_bytes()
    except OSError as error:
        raise ConnectionError(
            f"Cannot read the macOS Bluetooth helper: {error}"
        ) from error
    digest = hashlib.sha256(source).hexdigest()[:20]
    cache = Path.home() / "Library" / "Caches" / "crycut"
    target = cache / f"bluetooth-helper-{digest}"
    with _build_lock:
        if target.is_file() and os.access(target, os.X_OK):
            return target
        try:
            cache.mkdir(parents=True, exist_ok=True)
            tools = subprocess.run(
                ["/usr/bin/xcode-select", "-p"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if tools.returncode:
                raise ConnectionError(
                    "macOS Bluetooth support requires Apple Command Line Tools. "
                    "Install them with: xcode-select --install"
                )
            with tempfile.TemporaryDirectory(prefix="build-", dir=cache) as directory:
                output = Path(directory) / "bluetooth-helper"
                result = subprocess.run(
                    [
                        "/usr/bin/xcrun",
                        "clang",
                        "-fobjc-arc",
                        "-O2",
                        str(_SOURCE),
                        "-framework",
                        "Foundation",
                        "-framework",
                        "IOBluetooth",
                        "-o",
                        str(output),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
                if result.returncode:
                    raise ConnectionError(
                        "Cannot build the macOS Bluetooth helper: "
                        + result.stderr.strip()[-2000:]
                    )
                os.replace(output, target)
        except subprocess.TimeoutExpired as error:
            raise ConnectionError(
                "Building the macOS Bluetooth helper timed out."
            ) from error
        except OSError as error:
            raise ConnectionError(
                f"Cannot build the macOS Bluetooth helper: {error}"
            ) from error
    return target


def _failure(code: int | None, detail: str) -> OSError | ValueError:
    detail = detail.strip()
    if code is not None and code < 0:
        return ConnectionError(
            f"The macOS Bluetooth helper stopped unexpectedly (signal {-code})."
        )
    if not detail:
        detail = "The macOS Bluetooth helper closed the connection."
    if code == 2:
        return ValueError(detail)
    if code == 3:
        return TimeoutError(detail)
    return ConnectionError(detail)


def _run(arguments: list[str], timeout: float) -> Any:
    helper = _helper()
    try:
        result = subprocess.run(
            [str(helper), *arguments],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as error:
        raise TimeoutError("macOS Bluetooth operation timed out.") from error
    if result.returncode:
        raise _failure(
            result.returncode, result.stderr.decode("utf-8", errors="replace")
        )
    try:
        return json.loads(result.stdout)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ConnectionError(
            "Invalid response from the macOS Bluetooth helper."
        ) from error


def discover(timeout: int) -> list[tuple[str, str]]:
    """Return paired and newly discovered classic Bluetooth device addresses and names."""
    result = _run(["discover", str(timeout)], timeout + 10)
    if not isinstance(result, list):
        raise ConnectionError(
            "Invalid discovery response from the macOS Bluetooth helper."
        )
    devices: list[tuple[str, str]] = []
    for item in result:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("address"), str)
            or not isinstance(item.get("name"), str)
        ):
            raise ConnectionError(
                "Invalid discovery response from the macOS Bluetooth helper."
            )
        try:
            address = _normalize(item["address"])
        except ValueError:
            continue
        name = "".join(ch for ch in item["name"] if ch.isprintable()).strip()
        devices.append((address, name))
    return devices


def resolve_channel(address: str, timeout: float) -> int:
    """Query the printer's Serial Port service and return its RFCOMM channel."""
    result = _run(["resolve", _normalize(address), str(timeout)], timeout + 5)
    channel = result.get("channel") if isinstance(result, dict) else None
    if type(channel) is not int or not 1 <= channel <= 30:
        raise ConnectionError(
            "Invalid channel response from the macOS Bluetooth helper."
        )
    return channel


class MacRFCOMMConnection:
    """Socket-like RFCOMM connection backed by a native helper process."""

    def __init__(self) -> None:
        """Create a connection that opens when connect is called."""
        self._timeout: float | None = 10.0
        self._process: subprocess.Popen[bytes] | None = None
        self._stderr: Any = None
        self._input = bytearray()
        self._data = bytearray()
        self._eof = False

    def __enter__(self) -> "MacRFCOMMConnection":
        """Return this connection for use in a context manager."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the connection when leaving the context manager."""
        self.close()

    def settimeout(self, timeout: float | None) -> None:
        """Set the timeout in seconds for subsequent operations."""
        if timeout is not None and timeout < 0:
            raise ValueError("Timeout must be non-negative")
        self._timeout = timeout

    def _deadline(self) -> float | None:
        return None if self._timeout is None else time.monotonic() + self._timeout

    @staticmethod
    def _remaining(deadline: float | None) -> float | None:
        if deadline is None:
            return None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("macOS Bluetooth operation timed out.")
        return remaining

    def _active(self) -> subprocess.Popen[bytes]:
        if self._process is None:
            raise ConnectionError("Bluetooth connection is closed.")
        return self._process

    def _ended(self) -> OSError | ValueError:
        process = self._active()
        try:
            code = process.wait(timeout=0.2)
        except subprocess.TimeoutExpired:
            code = None
        detail = ""
        if self._stderr is not None:
            self._stderr.seek(0)
            detail = self._stderr.read().decode("utf-8", errors="replace")
        return _failure(code, detail)

    def _frame(self, deadline: float | None) -> tuple[bytes, bytes] | None:
        process = self._active()
        assert process.stdout is not None
        fd = process.stdout.fileno()
        while True:
            if len(self._input) >= _HEADER.size:
                kind, length = _HEADER.unpack_from(self._input)
                if length > _MAX_FRAME:
                    raise ConnectionError(
                        "Invalid frame from the macOS Bluetooth helper."
                    )
                end = _HEADER.size + length
                if len(self._input) >= end:
                    payload = bytes(self._input[_HEADER.size : end])
                    del self._input[:end]
                    return kind, payload
            ready, _, _ = select.select([fd], [], [], self._remaining(deadline))
            if not ready:
                raise TimeoutError("macOS Bluetooth operation timed out.")
            part = os.read(fd, 65536)
            if not part:
                return None
            self._input.extend(part)

    def connect(self, address: tuple[str, int]) -> None:
        """Open an RFCOMM channel to a Bluetooth address."""
        host, channel = address
        host = _normalize(host)
        if type(channel) is not int or not 1 <= channel <= 30:
            raise ValueError("RFCOMM channel must be 1-30")
        self._start([str(_helper()), "connect", host, str(channel)])

    def _start(self, command: list[str]) -> None:
        if self._process is not None:
            raise ConnectionError("Bluetooth connection is already open.")
        self._input.clear()
        self._data.clear()
        self._eof = False
        try:
            self._stderr = tempfile.TemporaryFile()  # noqa: SIM115 - closed by close()
            self._process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=self._stderr,
                bufsize=0,
            )
            assert self._process.stdin is not None
            os.set_blocking(self._process.stdin.fileno(), False)
            frame = self._frame(self._deadline())
            if frame is None:
                raise self._ended()
            if frame[0] != b"R":
                raise ConnectionError(
                    "Unexpected response from the macOS Bluetooth helper."
                )
        except BaseException:
            self.close()
            raise

    def sendall(self, data: bytes) -> None:
        """Send all bytes and wait for the helper to confirm the write."""
        process = self._active()
        assert process.stdin is not None
        deadline = self._deadline()
        view = memoryview(data)
        for offset in range(0, len(view), _MAX_FRAME):
            part = bytes(view[offset : offset + _MAX_FRAME])
            packet = memoryview(_HEADER.pack(b"D", len(part)) + part)
            fd = process.stdin.fileno()
            while packet:
                _, ready, _ = select.select([], [fd], [], self._remaining(deadline))
                if not ready:
                    raise TimeoutError("Bluetooth write timed out.")
                try:
                    written = os.write(fd, packet)
                except BlockingIOError:
                    continue
                except BrokenPipeError:
                    raise self._ended() from None
                packet = packet[written:]
            while True:
                frame = self._frame(deadline)
                if frame is None:
                    raise self._ended()
                kind, payload = frame
                if kind == b"W":
                    break
                if kind == b"D":
                    self._data.extend(payload)
                elif kind == b"E":
                    raise ConnectionError(payload.decode("utf-8", errors="replace"))
                elif kind == b"C":
                    self._eof = True
                    raise ConnectionError("Printer closed the Bluetooth connection.")
                else:
                    raise ConnectionError(
                        "Invalid frame from the macOS Bluetooth helper."
                    )

    def recv(self, size: int) -> bytes:
        """Receive available bytes, returning empty bytes after disconnection."""
        self._active()
        if size <= 0:
            return b""
        deadline = self._deadline()
        while not self._data and not self._eof:
            frame = self._frame(deadline)
            if frame is None:
                error = self._ended()
                process = self._active()
                if process.returncode not in (0, None):
                    raise error
                if process.returncode is None:
                    raise error
                self._eof = True
                break
            kind, payload = frame
            if kind == b"D":
                self._data.extend(payload)
            elif kind == b"C":
                self._eof = True
            elif kind == b"E":
                raise ConnectionError(payload.decode("utf-8", errors="replace"))
            else:
                raise ConnectionError("Invalid frame from the macOS Bluetooth helper.")
        part = bytes(self._data[:size])
        del self._data[:size]
        return part

    def close(self) -> None:
        """Close this RFCOMM channel without disconnecting other printer clients."""
        process, self._process = self._process, None
        try:
            if process is not None:
                if process.stdin is not None:
                    process.stdin.close()
                try:
                    process.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    try:
                        process.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                if process.stdout is not None:
                    process.stdout.close()
        finally:
            if self._stderr is not None:
                self._stderr.close()
                self._stderr = None
