# Brief: reconnect and server restart tests

## Overview
Add the missing server tests for a device that reconnects and for a server that restarts.

## Analysis
The tests already cover these points:
- A new idle connection closes the old one with 4000 (`test_gateway.py`).
- The turn limit stays after a reconnect (`test_gateway.py`).
- A socket close fails the waiting tool calls and drops a held confirm call (`test_gateway.py`, `test_qa_confirm_session.py`).
- A late `tool.result` from an old session has no effect (`test_qa_device_tools_failures.py`).
- A restart reads the voice settings again and clears the web sessions (`test_qa_settings_db_more.py`, `test_web_auth_qa_gaps.py`).
- MCP server reconnect (`test_mcp_reconnect*.py`).

No test covers these points:
- A disconnect or a replacement in the middle of a turn, through the gateway.
- Audio and history that must not cross to the new connection.
- A real server process that stops with a live device and starts again.

## Goals vs. Non-Goals
Goals: close the three gaps above.
Non-goals: firmware tests, soak, timing, heap, database code.

## Alternatives Weighed
| Option | Mechanism | Trade-off | Fails when |
|---|---|---|---|
| A. In process only | `TestClient`. A restart is a new app object. | Fast and simple. | The fault is in the real shutdown: close code, a task that blocks the exit, the port. |
| B. Real uvicorn process (chosen) | Start uvicorn as a subprocess on loopback. Connect with `websockets`. Send SIGTERM. Start it again. | About 3 to 5 s per test. Needs a free port. | The fault needs PostgreSQL or a model provider. |
| C. Compose restart | `docker compose restart server` in CI. | Closest to production. Slow, needs Docker and a database. | It is flaky or too slow for the gate. |

## Key Decisions
- Use the in-process client for reconnect tests, because they need a fake reply source.
- Use option B for the restart test.
- Add no product code. If a test finds a fault, report it first.
