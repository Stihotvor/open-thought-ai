"""The server app with an admin clock that SIGUSR1 moves past the password check window.

Run by uvicorn in the server process: a test cannot wait five minutes for the real window.
"""

import signal
import time

from ota_server.main import app
from ota_server.web.auth_deps import REAUTH_WINDOW_S

__all__ = ["app"]

skipped = 0.0


def late_monotonic() -> float:
    return time.monotonic() + skipped


def skip_window(_signal: int, _frame: object) -> None:
    global skipped  # noqa: PLW0603
    skipped += REAUTH_WINDOW_S + 1


app.state.auth.clock = late_monotonic
app.state.auth.sessions._clock = late_monotonic
signal.signal(signal.SIGUSR1, skip_window)
