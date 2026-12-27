"""Offline tests for the separate macOS Bluetooth helper."""

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

from crycut import discovery, macos_bluetooth as mac, transport
from crycut.commands import status

pytestmark = pytest.mark.native_macos

FAKE = r"""
import os, signal, struct, sys, time

mode = sys.argv[1]

def send(kind, data=b"", fragment=False):
    packet = struct.pack("!cI", kind, len(data)) + data
    if fragment:
        for byte in packet:
            os.write(1, bytes([byte]))
    else:
        while packet:
            packet = packet[os.write(1, packet):]

if mode == "refused":
    sys.stderr.write("connection refused\n")
    sys.exit(1)
if mode == "hang-open":
    time.sleep(30)
    sys.exit(0)
send(b"R")
if mode == "crash":
    sys.exit(7)
if mode == "oversized":
    os.write(1, struct.pack("!cI", b"D", 2 * 1024 * 1024))
    time.sleep(30)
if mode == "idle":
    time.sleep(30)
if mode == "remote-close":
    send(b"D", b"last")
    send(b"C")
    sys.exit(0)

while True:
    header = sys.stdin.buffer.read(5)
    if not header:
        break
    kind, length = struct.unpack("!cI", header)
    data = sys.stdin.buffer.read(length)
    if mode == "write-error":
        send(b"E", b"write failed")
        sys.exit(1)
    send(b"D", b"before", fragment=True)
    send(b"W")
    send(b"D", data)
send(b"C")
"""


@pytest.fixture
def fake(tmp_path, monkeypatch):
    script = tmp_path / "fake_helper.py"
    script.write_text(FAKE)
    executable = tmp_path / "helper"
    executable.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$FAKE_MODE"\n'
    )
    executable.chmod(0o755)
    monkeypatch.setattr(mac, "_helper", lambda: executable)

    def connect(mode="echo", timeout=2):
        monkeypatch.setenv("FAKE_MODE", mode)
        connection = mac.MacRFCOMMConnection()
        connection.settimeout(timeout)
        return connection

    return connect


def read_exact(connection, size):
    result = b""
    while len(result) < size:
        part = connection.recv(size - len(result))
        assert part
        result += part
    return result


def test_fragmented_data_and_repeated_connections(fake):
    for _ in range(3):
        connection = fake()
        with connection:
            connection.connect(("aa-bb-cc-dd-ee-ff", 2))
            process = connection._process
            connection.sendall(b"\x00\x01hello")
            assert read_exact(connection, 13) == b"before\x00\x01hello"
            connection.sendall(b"")
        assert process.poll() == 0
        connection.close()
        with pytest.raises(ConnectionError, match="closed"):
            connection.recv(1)


@pytest.mark.parametrize(
    "mode,error,message",
    [
        ("refused", ConnectionError, "connection refused"),
        ("hang-open", TimeoutError, "timed out"),
    ],
)
def test_connection_failure_cleans_up(fake, mode, error, message):
    connection = fake(mode, timeout=0.5)
    with pytest.raises(error, match=message):
        connection.connect(("AA:BB:CC:DD:EE:FF", 1))
    assert connection._process is None


@pytest.mark.parametrize(
    "mode,error,message",
    [
        ("crash", ConnectionError, "closed the connection"),
        ("oversized", ConnectionError, "Invalid frame"),
        ("idle", TimeoutError, "timed out"),
    ],
)
def test_helper_failure_is_reported_and_process_stops(fake, mode, error, message):
    connection = fake(mode, timeout=0.5)
    with connection:
        connection.connect(("AA:BB:CC:DD:EE:FF", 1))
        process = connection._process
        with pytest.raises(error, match=message):
            connection.recv(10)
    assert process.poll() is not None


def test_remote_close_preserves_pending_data(fake):
    with fake("remote-close") as connection:
        connection.connect(("AA:BB:CC:DD:EE:FF", 1))
        assert connection.recv(2) == b"la"
        assert connection.recv(10) == b"st"
        assert connection.recv(10) == b""


def test_write_error(fake):
    with fake("write-error") as connection:
        connection.connect(("AA:BB:CC:DD:EE:FF", 1))
        with pytest.raises(ConnectionError, match="write failed"):
            connection.sendall(b"status")


@pytest.mark.parametrize(
    "address,channel",
    [("invalid", 1), ("AA:BB:CC:DD:EE:FF", 0), ("AA:BB:CC:DD:EE:FF", 31)],
)
def test_invalid_connection_does_not_start_helper(monkeypatch, address, channel):
    helper = Mock()
    monkeypatch.setattr(mac, "_helper", helper)
    with pytest.raises(ValueError):
        mac.MacRFCOMMConnection().connect((address, channel))
    helper.assert_not_called()


def test_discovery_and_dynamic_channel(monkeypatch):
    run = Mock(
        side_effect=[
            [
                {"address": "aa-bb-cc-dd-ee-ff", "name": "StickerPix\n Test"},
                {"address": "11:22:33:44:55:66", "name": "Headphones"},
                {"address": "invalid", "name": "StickerPix"},
            ],
            {"channel": 2},
        ]
    )
    monkeypatch.setattr(mac, "bluetooth_platform", lambda: True)
    monkeypatch.setattr(mac, "_run", run)
    printers = discovery.discover_printers(3)
    assert [(p.address, p.name) for p in printers] == [
        ("AA:BB:CC:DD:EE:FF", "StickerPix Test")
    ]
    assert transport.resolve_rfcomm_channel("AA:BB:CC:DD:EE:FF") == 2
    assert run.call_args_list[0].args[0] == ["discover", "3"]
    assert run.call_args_list[1].args[0][:2] == ["resolve", "AA:BB:CC:DD:EE:FF"]


@pytest.mark.parametrize(
    "code,error", [(1, ConnectionError), (2, ValueError), (3, TimeoutError)]
)
def test_helper_command_errors(monkeypatch, code, error):
    monkeypatch.setattr(mac, "_helper", lambda: Path("/helper"))
    monkeypatch.setattr(
        mac.subprocess,
        "run",
        Mock(return_value=subprocess.CompletedProcess([], code, b"", b"failed")),
    )
    with pytest.raises(error, match="failed"):
        mac.resolve_channel("AA:BB:CC:DD:EE:FF", 1)


@pytest.mark.parametrize("response", [b"not json", b"{}", b'{"channel": 0}', b"[]"])
def test_invalid_channel_response(monkeypatch, response):
    monkeypatch.setattr(mac, "_helper", lambda: Path("/helper"))
    monkeypatch.setattr(
        mac.subprocess,
        "run",
        Mock(return_value=subprocess.CompletedProcess([], 0, response, b"")),
    )
    with pytest.raises(ConnectionError):
        mac.resolve_channel("AA:BB:CC:DD:EE:FF", 1)


def test_status_uses_macos_connection(monkeypatch, printer_config, capsys):
    monkeypatch.setattr(mac, "bluetooth_platform", lambda: True)
    monkeypatch.setattr(status, "PRINTER_CONFIG", printer_config)
    monkeypatch.setattr(status, "resolve_rfcomm_channel", Mock(return_value=2))
    connection = MagicMock()
    connection.__enter__.return_value.connect.side_effect = OSError("unavailable")
    monkeypatch.setattr(mac, "MacRFCOMMConnection", Mock(return_value=connection))
    linux = Mock(side_effect=AssertionError("Linux socket used"))
    monkeypatch.setattr(status.socket, "socket", linux)
    assert status.main(["--json"]) == 1
    assert json.loads(capsys.readouterr().out) == {"error": "unavailable"}
    connection.__enter__.return_value.connect.assert_called_once_with(
        ("AA:BB:CC:DD:EE:FF", 2)
    )
    linux.assert_not_called()


@pytest.mark.skipif(sys.platform != "darwin", reason="requires macOS")
def test_native_helper_builds_and_echoes_offline(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    helper = mac._helper()
    assert helper.is_file()
    modified = helper.stat().st_mtime_ns
    assert mac._helper() == helper
    assert helper.stat().st_mtime_ns == modified
    for _ in range(2):
        with mac.MacRFCOMMConnection() as connection:
            connection.settimeout(3)
            connection._start([str(helper), "self-test"])
            process = connection._process
            for payload in (b"status", bytes(range(256)) * 300):
                connection.sendall(payload)
                assert read_exact(connection, len(payload)) == payload
        assert process.poll() == 0
    invalid = subprocess.run(
        [str(helper), "connect", "invalid", "1"], capture_output=True, timeout=3
    )
    assert invalid.returncode == 2
