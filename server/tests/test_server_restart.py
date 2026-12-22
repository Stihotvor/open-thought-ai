"""A server restart does not stop the device for good (issue #39): SIGTERM, then a new start."""

import hashlib
import json
import os
import re
import signal
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from test_qa_logging import child_env, command
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import ClientConnection, connect

from ota_server.protocol import AUDIO_CHUNK, BYTES_PER_SECOND

DEVICE_ID = "test"
TOKEN = "restart-test-token"
WAIT_S = 5.0


def start(tmp_path: Path, err: Path, *extra: str) -> subprocess.Popen[bytes]:
    with err.open("w") as err_file:
        return subprocess.Popen(  # noqa: S603
            command(*extra), stderr=err_file, cwd=tmp_path, env=child_env()
        )


def wait_port(process: subprocess.Popen[bytes], err: Path) -> int:
    deadline = time.monotonic() + WAIT_S
    while True:
        found = re.search(r"running on http://127\.0\.0\.1:(\d+)", err.read_text())
        if found:
            return int(found.group(1))
        assert process.poll() is None, err.read_text()
        assert time.monotonic() < deadline, err.read_text()
        time.sleep(0.05)


def open_device(port: int) -> ClientConnection:
    return connect(
        f"ws://127.0.0.1:{port}/v1/device",
        additional_headers={"Authorization": f"Bearer {TOKEN}", "Device-Id": DEVICE_ID},
        proxy=None,
        open_timeout=WAIT_S,
        close_timeout=1,
    )


def read(ws: ClientConnection) -> dict[str, Any] | bytes:
    frame = ws.recv(timeout=WAIT_S)
    if isinstance(frame, bytes):
        return frame
    message: dict[str, Any] = json.loads(frame)
    return message


def hello(ws: ClientConnection) -> None:
    ws.send(json.dumps({"type": "hello", "proto": 1}))
    reply = read(ws)
    assert isinstance(reply, dict) and reply["type"] == "hello", reply


def speak(ws: ClientConnection, seconds: float) -> int:
    """Send one turn of audio and return its turn id."""
    ws.send(json.dumps({"type": "listen.start"}))
    started = read(ws)
    assert isinstance(started, dict) and started["type"] == "turn.start", started
    turn: int = started["turn"]
    pcm = b"\x01\x00" * int(seconds * BYTES_PER_SECOND / 2)
    for offset in range(0, len(pcm), AUDIO_CHUNK):
        ws.send(bytes([turn]) + pcm[offset : offset + AUDIO_CHUNK])
    ws.send(json.dumps({"type": "listen.stop", "turn": turn}))
    return turn


def not_ended(frame: dict[str, Any] | bytes) -> dict[str, Any] | bytes:
    assert isinstance(frame, bytes) or frame["type"] != "reply.end", frame
    return frame


def read_until_mid_reply(ws: ClientConnection) -> None:
    started = audio = False
    while not (started and audio):
        frame = not_ended(read(ws))
        if isinstance(frame, bytes):
            audio = True
        elif frame["type"] == "reply.start":
            started = True


def close_code_after_sigterm(ws: ClientConnection, process: subprocess.Popen[bytes]) -> int:
    process.send_signal(signal.SIGTERM)
    with pytest.raises(ConnectionClosed) as closed:
        while True:
            not_ended(read(ws))
    assert closed.value.rcvd is not None, closed.value
    return closed.value.rcvd.code


def echo_turn(ws: ClientConnection) -> None:
    turn = speak(ws, 0.5)
    assert turn == 1
    while True:
        frame = read(ws)
        if isinstance(frame, dict) and frame["type"] == "reply.end":
            assert (frame["turn"], frame["reason"]) == (1, "done"), frame
            return


def test_sigterm_mid_reply_then_restart_on_the_same_port(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for name in list(os.environ):
        if name.startswith("OTA_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("OTA_DEVICE_ID", DEVICE_ID)
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", hashlib.sha256(TOKEN.encode()).hexdigest())
    first_err, second_err = tmp_path / "stderr1", tmp_path / "stderr2"
    processes = [start(tmp_path, first_err)]
    try:
        port = wait_port(processes[0], first_err)
        with open_device(port) as ws:
            hello(ws)
            speak(ws, 2)  # more than the start credit, so the reply stays open
            read_until_mid_reply(ws)
            assert close_code_after_sigterm(ws, processes[0]) == 1012
        assert processes[0].wait(timeout=5) == -signal.SIGTERM, first_err.read_text()
        log = first_err.read_text()
        assert "Application shutdown complete" in log, log
        assert "Traceback" not in log, log

        processes.append(start(tmp_path, second_err, "--port", str(port)))
        assert wait_port(processes[1], second_err) == port
        with open_device(port) as ws:
            hello(ws)
            echo_turn(ws)
    finally:
        for process in processes:
            process.kill()
            process.wait(timeout=5)
