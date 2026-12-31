# User guide

This is the first guide to read. It takes you from a clean checkout to a working device.
The steps use the local models: speech and chat run on your own host. No cloud account is needed.

## What is not verified

Some parts have tests, but nobody has run them live. You confirm them in the first manual test.
- Model quality on your host. The Qwen3.5 4B model (`unsloth/Qwen3.5-4B-GGUF:Q4_K_M`) answered and called tools correctly in English, Polish and Ukrainian in a short test on a cloud CPU (2026-12-29). It uses about 3.3 GB of its 3.5 GB limit, so do not lower the limit. It is slow: the first sound came 7 to 27 seconds after the question. Turns with a tool and the first turn were the slowest. It sometimes sets a face that nobody asked for.
- Speaches. The model install, TTS and STT work for English, Polish and Ukrainian (tested 2026-12-17 on CPU). The listening quality of the Polish and Ukrainian voices is not judged. Speech to text with `faster-whisper-small` runs in 8 bits, because 32-bit floats do not fit the 1536 MB limit. It takes about 4 seconds for a short question with the default 1.5 CPU limit (cloud machine, 2026-12-29). A slower host needs more.
- The web flasher in a real browser. The tests read the vendored script and the page headers. They do not run Chrome or Edge.
- The firmware on a board, in part. The Docker build runs end to end and the `firmware` service installs `merged.bin`. Older versions ran on a board, flashed over USB with the ESP-IDF tools. See "Verified on the board" below.
- Speed. A 4B model on a CPU is slow. We do not expect the 5 s goal for local chat.

If one of these fails, report it. Do not work around it in silence.

### Verified on the board

| What ran on a board | Date | Source |
|---|---|---|
| Server link, push-to-talk and echo, with smooth playback. Minimum free heap 43.5 KB | 2026-11-16 | [delivery plan](../delivery-plan.md), M2 |
| Confirm flow up to the tool call: the question, the spoken "yes" and one `tool.call`. The board did not answer the call. That fault is fixed since, but the fix has no board run | 2026-11-24 | [PR 76](https://github.com/Stihotvor/open-thought-ai/pull/76) |
| Start without a display, and Wi-Fi | 2026-12-23 | [PR 132](https://github.com/Stihotvor/open-thought-ai/pull/132) |
| 10 barge-ins in echo mode, with button events from a temporary firmware | 2026-12-23 | [abort-timing.md](abort-timing.md) |

No board run is recorded for these parts:
- The device tools (volume, face, status) after the fix of 2026-11-24.
- The sound of each error code.
- A barge-in with the real button during a spoken reply.
- A connected display with the display code of 2026-12-23.
- A flash with `merged.bin` or the web flasher.
- Reconnect after a server restart, and the 24 hour soak.

## Install

You need:
- A Linux host with Docker and the compose plugin.
- 4 CPU cores and 6 GB of memory. See "Resource budget" below.
- Chrome or Edge on a machine with a USB cable to the device.

Steps:
1. Clone the repository and open it in a shell.
2. Build the server image: `docker compose build server`.
3. Run `scripts/setup.sh`.

The setup script writes three files: `.env`, `.env.migrate` and `.env.setup`. All have mode 600 and Git ignores them.
- `.env` holds the server settings and the app database URL.
- `.env.migrate` holds the owner database URL. Only `migrate` reads it.
- `.env.setup` holds the Postgres passwords. Only `postgres` and `db-setup` read it.

The script prints the device token and the admin password once. Copy both now. The script never shows them again.
It refuses to replace existing files. Add `--force` to replace them.
`--force` makes new database passwords. If the Postgres volume exists, run `docker compose down -v` first. This deletes the database data. Without it, Postgres keeps the old passwords and the login fails.
The script needs the server image. Run `docker compose build server` before `scripts/setup.sh`.

## First start

1. Run `docker compose up`.
2. Wait. The first start is slow. It builds the firmware and downloads the models.

The services start in this order:
1. `postgres` starts and becomes healthy.
2. `db-setup` creates the roles and the schema, then exits.
3. `migrate` applies the migrations, then exits.
4. `firmware` builds the firmware and the flasher files, then exits.
5. `server` starts. The profile `local` also starts `speaches` and `llm`.
6. `speaches-models` installs the speech models into `speaches`, then exits. The first start downloads about 1 GB. Wait for exit code 0 before the first voice turn.

Check each step with `docker compose ps -a`. The one-shot services must show exit code 0.

Open the logs of the model services if a start fails: `docker compose logs llm`.
The model services run with a read-only file system. If one refuses to start, report it.

## Resource budget

The local stack needs far more than the old limit of 1.2 CPU and 1800 MB.

| Service | CPUs | Memory MB |
|---|---|---|
| server | 0.5 | 256 |
| postgres | 0.3 | 256 |
| speaches | 1.5 | 1536 |
| llm | 3.0 | 3584 |
| total | 5.3 | 5632 |

These are limits, not measurements. The one-shot services run first and exit, so they are not in the total.
Without the profile `local` (cloud switch) the total is 0.8 CPU and 512 MB. The optional nightly backup adds 0.2 CPU and 64 MB.
The total is about three times the old budget. It does not fit next to other large services on a 6 GB host.
Run `docker stats` during a turn and compare. You can change each limit in `.env`.

## First login

1. Open `http://127.0.0.1:8000/login` on the host. The port is `OTA_PORT`.
2. Enter the admin password from the setup script.

The setup script puts the compose gateway address `172.29.77.1` in `OTA_WEB_ALLOWED_CLIENTS`. Docker shows host requests with this address.
For a browser on another machine, see [web-ui.md](web-ui.md).

Security note. With standard Docker, a remote LAN client keeps its own address and cannot reach the admin pages. With rootless Docker or Docker Desktop, every client can look like the gateway. Then the admin pages are open to the LAN with only the password over plain http. Publish the port on `127.0.0.1` or put a TLS proxy in front and set `OTA_WEB_TRUSTED_PROXIES`.

The pages are Status, Settings, Device, Tools, MCP servers, History and Flasher.

## Flash the device

Use the web flasher. The USB cable is the only way to update the device.

### Web flasher
1. Connect the device to your computer with USB.
2. Open `/flasher` in Chrome or Edge. Web Serial needs `https://` or `http://localhost`.
3. For a LAN address, put a TLS proxy in front. See the proxy recipe in [web-ui.md](web-ui.md). Or use the USB fallback.
4. For the first flash, tick "Erase first". Then choose "Erase device" in the install dialog.
5. Click install and pick the serial port.

Erase first on a new board. The saved Wi-Fi password and token are in plain flash memory, and other firmware can read them. See [security.md](../security.md).
Not verified: the flasher in a real browser. Confirm in the first manual test that the dialog opens and flashes.

### USB fallback
Use this when the browser has no Web Serial. Run the ESP-IDF tools in the firmware container or on your machine.
1. Run `idf.py set-target esp32c3 build` in `firmware/`.
2. Run `idf.py -p <port> erase-flash flash`.

The firmware build needs network on the first run and is slow.

## SoftAP setup

The device needs Wi-Fi, the server URL and the token.
1. Hold the button for 5 seconds. The device starts its own Wi-Fi network for 5 minutes.
2. Read the network password and the PIN on the OLED display.
3. Join the network from your phone. Open the setup page.
4. Enter the PIN, your Wi-Fi name and password, the server URL `ws://<host-ip>:8000/v1/device` and the device token.
5. Save. The device restarts and connects.

Use the token from the setup script. The device shows the token never again.

## Settings

Open Settings to change the language, voice, system prompt, volume, retention days and speech cap.
A saved change needs no restart. The device gets a new volume at once. A new language, voice, system prompt or speech cap applies from your next turn. If you save while the device asks for a yes, answer in the old language.
If the page shows "Restart needed", the server could not apply the values that it names. Save again, or run `docker compose restart server`.
The voice setting wins when it is set. When it is empty, the server picks a voice for the language from `OTA_TTS_VOICE_EN`, `OTA_TTS_VOICE_PL` and `OTA_TTS_VOICE_UK`.
Set them in `.env` to the short Piper voice names, for example `amy`. See [speech-server.md](speech-server.md).
Each Piper voice is a model of its own, so the voice name alone does not change the voice. `OTA_TTS_MODEL_EN`, `OTA_TTS_MODEL_PL` and `OTA_TTS_MODEL_UK` name the voice model of one language, in place of `OTA_TTS_MODEL`. The setup script writes the Polish and Ukrainian lines.

`OTA_TIMEZONE` is the time zone for questions such as "What time is it?", for example `Europe/Warsaw`. The setup script takes it from your host. The default is UTC.

`OTA_TURN_DEADLINE_S` is the time limit for one turn. The default is 8 seconds. The setup script writes 60, because a CPU model is slow.

## Regenerate the token

Do this when a device is lost or the token leaks.
1. Open Device and choose "Regenerate token".
2. Enter your password again.
3. Copy the new token. The page shows it once and the server stores only its hash.
4. The connected device is disconnected. Provision it again by SoftAP setup with the new token.

The new token replaces the one in `.env`. If you remove the database, the server uses the token hash from `.env` again.

## Delete stale tools

The Tools page marks a tool "stale" when the server has not listed it for 30 days.
1. Open Tools and find the stale tool.
2. Choose "Delete" and enter your password again.

The server refuses to delete a live tool. The device tools cannot be deleted.

## MCP tools

You add remote MCP servers on the MCP servers page, or in the servers file. See [mcp-servers.md](mcp-servers.md).
A new tool starts off and asks for a spoken yes. Pin each tool by its hash in the file, then restart the server.

## Backup

The data is in two Docker volumes.
- `pgdata` holds the database. The nightly backup saves it, but it is off until you turn it on.
- `firmware-out` holds the built firmware. You can rebuild it.

See [backup.md](backup.md): how to turn it on, restore, and keep a copy on another machine.

## Break-glass unlock

Too many wrong passwords lock the login. To clear the lock at once, run this on the host:

```
docker compose exec server ota-admin-unlock
```

The command writes a file in a private memory directory. The next login attempt clears the lock and deletes the file.
The server writes an `admin_unlocked` row to the audit log. A restart also clears the lock.

## Update an older install

An `.env` file from before 2026-12-30 keeps its old values. Add or change these lines, then run `docker compose up -d`:

```bash
OTA_TTS_MODEL_PL=speaches-ai/piper-pl_PL-darkman-medium
OTA_TTS_MODEL_UK=speaches-ai/piper-uk_UA-ukrainian_tts-medium
OTA_TIMEZONE=Europe/Warsaw
OTA_TURN_DEADLINE_S=60
OTA_CHAT_MODEL=qwen3.5-4b
```

Put your own time zone in `OTA_TIMEZONE`. The new chat model is a download of about 2.7 GB.

## Cloud switch

Use cloud models instead of local ones. This frees about 4.5 CPU and 5 GB.
1. Remove `COMPOSE_PROFILES=local` and the local model lines from `.env`, also `OTA_TTS_MODEL_PL` and `OTA_TTS_MODEL_UK`.
2. Set `OTA_CHAT_MODEL`, `OTA_STT_MODEL` and `OTA_TTS_MODEL` to the cloud model names.
3. Set `OTA_MODEL_BASE_URL` and `OTA_MODEL_KEY`. The `.env.example` file has the block.
4. Keep `OTA_PIPELINE=voice`.
5. Set `OTA_TURN_DEADLINE_S` back to 8 or remove it.
6. Run `docker compose up -d`.

To keep the local profile but use another chat model, set `OTA_LOCAL_CHAT_HF` in `.env` to another GGUF repo. No code change is needed. The default is Qwen3.5 4B Q4_K_M. For English only, Qwen3 1.7B is about three times faster: set `OTA_LOCAL_CHAT_HF=Qwen/Qwen3-1.7B-GGUF:Q8_0` and `OTA_CHAT_MODEL=qwen3-1.7b`. In Polish and Ukrainian it makes up words and skips tools.

## Restart after a settings change

Compose reads `.env` when it creates a container. Run `docker compose up -d` after you edit `.env`. A plain `restart` does not read it again.
A change from the Settings page needs no restart.

## Logs

Run `docker compose logs server`. To change the level or to collect the logs with Grafana Alloy, see [logging.md](logging.md).

## Troubleshooting

| Problem | What to do |
|---|---|
| `setup.sh` says a file exists | Add `--force`, or keep the files you have. |
| `llm` exits at start | Run `docker compose logs llm`. Set `OTA_LOCAL_CHAT_HF` to another GGUF. |
| `speaches` or `llm` refuses read-only mode | Report it. The exception is then recorded. |
| Other machines reach the login page | The gateway `172.29.77.1` is in `OTA_WEB_ALLOWED_CLIENTS`. With rootless Docker or Docker Desktop, all clients can look like the gateway. Publish the port on `127.0.0.1` or use a TLS proxy and set `OTA_WEB_TRUSTED_PROXIES`. |
| `setup.sh --force` breaks the database login | Run `docker compose down -v`, then run the script again. |
| `setup.sh` cannot run | Run `docker compose build server` first. |
| The login gives 404 | Add your client address to `OTA_WEB_ALLOWED_CLIENTS`. See [web-ui.md](web-ui.md). |
| The login gives 429 | Wait 15 minutes, or use the break-glass unlock. |
| The flasher button does nothing | Use Chrome or Edge, and `https://` or `localhost`. Or use the USB fallback. |
| A turn times out | Raise `OTA_TURN_DEADLINE_S`. Check `docker stats` for CPU limits. |
| The server does not start | Run `docker compose logs server`. The error names the setting. |

## Manual tests you run

The owner runs these tests. The plan lists them in [delivery-plan.md](../delivery-plan.md).
- Model load and tool calls with the local chat model.
- The web flasher in a real browser, and the first flash.
- The firmware build in Docker.
- Latency: see [latency-run.md](latency-run.md).
- Fallback: see [litellm-fallback.md](litellm-fallback.md).
- Confirm flow: see [confirm-test.md](confirm-test.md).
- Reconnect, server restart and the 24 hour soak: see [soak-run.md](soak-run.md).
- Abort timing: see [abort-timing.md](abort-timing.md).
