"""The server under test: a uvicorn child process with the settings of a real install."""

import hashlib
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from ota_server.web.auth_password import hash_password

from ..pg_support import AppInstance
from .fake_device import Device
from .fake_models import FakeModels

HERE = Path(__file__).parent
START_S = 30.0
STOP_S = 10.0
TOKEN = "e2e-device-token-0123456789abcdef0123456789"
PASSWORD = "e2e-Admin-pass-9"
RUNNING = re.compile(r"running on http://127\.0\.0\.1:(\d+)")
CSRF = re.compile(r'name="csrf" value="([^"]+)"')


@dataclass
class Stack:
    instance: AppInstance
    models: FakeModels
    folder: Path
    env: dict[str, str] = field(default_factory=dict)  # extra OTA_ settings of a test
    app: str = "ota_server.main:app"
    port: int = 0
    process: subprocess.Popen[bytes] | None = None

    @property
    def log_file(self) -> Path:
        return self.folder / "server.log"

    def environment(self) -> dict[str, str]:
        """No OTA_ or MCP_ value of the caller's shell reaches the server."""
        database_url = self.instance.app.database_url
        assert database_url is not None
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("OTA_", "MCP_"))}
        return {
            **clean,
            "OTA_DEVICE_ID": self.instance.app.device_id,
            "OTA_DEVICE_TOKEN_SHA256": hashlib.sha256(TOKEN.encode()).hexdigest(),
            "OTA_DATABASE_URL": database_url.get_secret_value(),
            "OTA_PIPELINE": "voice",
            "OTA_TURNS_PER_MINUTE": "600",
            "OTA_TURN_BURST": "20",
            "OTA_WEB_ENABLED": "true",
            "OTA_ADMIN_PASSWORD_HASH": hash_password(PASSWORD),
            "OTA_MODEL_BASE_URL": self.models.base_url,
            **{f"OTA_{role}_MODEL": f"{role.lower()}-model" for role in ("CHAT", "STT", "TTS")},
            **{f"OTA_{role}_RATE": "100" for role in ("CHAT", "STT", "TTS")},
            **{f"OTA_{role}_BURST": "100" for role in ("CHAT", "STT", "TTS")},
            **self.env,
        }

    def start(self) -> None:
        command = [sys.executable, "-m", "uvicorn", self.app, "--app-dir", str(HERE)]
        with self.log_file.open("w") as log:
            self.process = subprocess.Popen(  # noqa: S603
                [*command, "--host", "127.0.0.1", "--port", "0"],
                stdout=log,
                stderr=subprocess.STDOUT,
                cwd=self.folder,  # no .env file here
                env=self.environment(),
            )
        deadline = time.monotonic() + START_S
        while (found := RUNNING.search(self.log())) is None:
            assert self.process.poll() is None, self.log()
            assert time.monotonic() < deadline, self.log()
            time.sleep(0.05)
        self.port = int(found.group(1))

    def stop(self) -> None:
        if self.process is None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=STOP_S)
        finally:
            self.process.kill()
            self.process.wait(timeout=STOP_S)
            self.process = None

    def restart(self) -> None:
        self.stop()
        self.start()

    def reindex(self) -> None:
        """Run ota-memory-reindex with the settings of the server."""
        code = "import sys; from ota_server.memory.reindex_cli import main; sys.exit(main([]))"
        command = [sys.executable, "-c", code]
        subprocess.run(command, cwd=self.folder, env=self.environment(), check=True)  # noqa: S603

    def log(self) -> str:
        return self.log_file.read_text()

    @contextmanager
    def device(self, token: str = TOKEN) -> Iterator[Device]:
        """A connected device after hello."""
        with Device(self.port, token) as device:
            device.hello()
            yield device

    @contextmanager
    def browser(self) -> Iterator["Browser"]:
        base = f"http://127.0.0.1:{self.port}"
        with httpx.Client(base_url=base, headers={"Origin": base}, trust_env=False) as client:
            yield Browser(client)


@dataclass
class Browser:
    """An admin's browser: keeps cookies and sends the csrf token of the page it is on."""

    client: httpx.Client

    def submit(self, page: str, action: str, **fields: str) -> httpx.Response:
        """Open the page, then post its form."""
        shown = self.client.get(page)
        token = CSRF.search(shown.text)
        assert token is not None, f"no form on {page}: HTTP {shown.status_code}"
        return self.client.post(action, data={**fields, "csrf": token.group(1)})

    def login(self, password: str = PASSWORD) -> httpx.Response:
        return self.submit("/login", "/login", password=password)
