# Decision: a distinct local sound per error code (issue #25)

Inputs: `requirements.md`, `brief.md`. Size: M. Scope: firmware and docs only.

## Overview
The device plays one 0.5 s recorded earcon for each of the 9 error codes, and one fallback earcon for an unknown code. A committed Python script generates the clips as raw PCM files. ESP-IDF embeds them in the app with `EMBED_FILES`. The server and the wire protocol do not change.

## Goals and Non-Goals
Goals:
- The user can tell the 9 codes apart by sound alone.
- Anyone can rebuild the clips from the script, with the same result.
- Host tests cover the code-to-sound map and the clip files.

Non-Goals:
- Spoken or per-language clips.
- A different face per code.
- Server changes or new error codes.
- Firmware tests in CI (recommended follow-up).

## Technical Plan
1. `firmware/tools/gen_sounds.py` (standard library only) writes 10 files `firmware/main/sounds/<name>.pcm`: 16 kHz, signed 16-bit little-endian, mono, 0.5 s or shorter, even byte count. Each earcon has a distinct shape (pitch, contour, rhythm), with short fade-in and fade-out against clicks. The script is deterministic: the same script gives the same bytes. The generated files are committed.
2. `proto.h` and `proto.c` get `error_sound_t` (10 values, `SOUND_UNKNOWN` last) and `proto_error_sound(const char *code)`. NULL or an unknown code returns `SOUND_UNKNOWN`.
3. A new `sounds.c` and `sounds.h` map `error_sound_t` to the embedded start and end symbols, and give `sounds_play(error_sound_t)`, which calls `audio_play()`.
4. `link.c` stores the sound of each `error` message (including `too_many_turns`) and gives `link_error_sound()`. It logs one `ESP_LOGW` with the turn, the truncated raw code and the sound.
5. `main.c`: `turn_failed()` calls `sounds_play(link_error_sound())` in place of `audio_tone(330, 200)`. The `LINK_REFUSED` path already calls `turn_failed()`, so it gets the `too_many_turns` clip. `player_flush()` stays first.
6. Docs: `docs/protocol.md` (the `error` row: "a local sound per code") and `firmware/README.md` (the Errors bullet, a table of the 10 sounds, and the manual check steps).

## Alternatives Considered
From `brief.md`:
1. Raw PCM files with `EMBED_FILES`: chosen.
2. Generated C arrays: no CMake change, but an unreadable diff.
3. A separate data partition: a partition change, a second flash step, and a risk that the app and the clips get out of step.
4. Synthesis on the device with `audio_tone()`: no flash cost, but the user chose recorded clips.

Reason for 1: the build stays simple, the clips stay reviewable as audio files, and no partition change is needed. It gives up: 160 KB of flash (no compression), and the clips play on the app task for up to 0.5 s.

## Detailed Implementation
- `firmware/tools/gen_sounds.py`: new. It is the single source of the clips. It fails if a clip is longer than 0.5 s or has an odd byte count.
- `firmware/main/sounds/*.pcm`: new, generated, 10 files.
- `firmware/main/CMakeLists.txt`: add `sounds.c` to `SRCS` and the 10 files to `EMBED_FILES`.
- `firmware/main/proto.h`, `proto.c`: the enum and the pure map, so host tests cover it.
- `firmware/main/sounds.h`, `sounds.c`: new. The table of embedded clips and `sounds_play()`. This is the only file that knows the symbol names.
- `firmware/main/link.h`, `link.c`: store and expose the last error sound, and log it.
- `firmware/main/main.c`: `turn_failed()` plays the clip.
- `firmware/test/test_proto.c`: cases for all 9 codes, an unknown code and NULL.
- `firmware/test/test_sounds.c`: each `.pcm` file has an even byte count, is 16000 bytes or less (0.5 s), and the total is under 200 KB. `firmware/test/Makefile` runs it.
- `docs/protocol.md`, `firmware/README.md`: as in the Technical Plan.

## Sound table
This table is the single source of names for T1, T2 and T3. The symbol of each file is `_binary_<file>_start` and `_binary_<file>_end`, with the dot as `_` (for example `_binary_no_speech_pcm_start`). Amplitude: 12000 peak (the same as `TONE_AMPLITUDE`, `audio.c:105`). Each note has a 10 ms linear fade-in and fade-out. Gap: silence between notes.

| Code | Enum | File | Earcon (notes in Hz / ms, gap ms) | Length |
|---|---|---|---|---|
| `no_speech` | `SOUND_NO_SPEECH` | `no_speech.pcm` | 660/120, gap 60, 660/120 (soft double) | 300 ms |
| `stt_failed` | `SOUND_STT_FAILED` | `stt_failed.pcm` | 880/100, 660/100, 440/150 (falling, 3 notes) | 350 ms |
| `llm_failed` | `SOUND_LLM_FAILED` | `llm_failed.pcm` | 523/100, 392/100, 262/200 (falling, low end) | 400 ms |
| `rate_limited` | `SOUND_RATE_LIMITED` | `rate_limited.pcm` | 440/80 x 4, gaps 40 (fast pulses) | 440 ms |
| `tts_failed` | `SOUND_TTS_FAILED` | `tts_failed.pcm` | 784/100, 587/100, 392/150, gap 50, 392/80 | 480 ms |
| `too_many_turns` | `SOUND_TOO_MANY_TURNS` | `too_many_turns.pcm` | 330/80, gap 40, 330/80, gap 40, 330/80 (low triple) | 320 ms |
| `tool_timeout` | `SOUND_TOOL_TIMEOUT` | `tool_timeout.pcm` | chirp 400 to 800 over 250, gap 50, 400/100 | 400 ms |
| `confirm_timeout` | `SOUND_CONFIRM_TIMEOUT` | `confirm_timeout.pcm` | 587/150, 440/250 (two-note fall) | 400 ms |
| `internal` | `SOUND_INTERNAL` | `internal.pcm` | 220/400 with 8 Hz tremolo | 400 ms |
| (unknown) | `SOUND_UNKNOWN` | `unknown.pcm` | 330/200 (today's beep) | 200 ms |

`SOUND_UNKNOWN` is the last enum value. `SOUND_COUNT` follows it.

## Review round 2 decisions
- Reset rule (changed in build review): `link.c` stores the sound only right before it posts `LINK_ERROR` or `LINK_REFUSED`, so a dropped message never replaces it. `link_error_sound()` takes the sound with one atomic exchange and leaves `SOUND_UNKNOWN`. There is no reset at `turn.start`, because that reset could clear a sound before the app task reads it. A missing value plays the fallback.
- Generator safety: `gen_sounds.py` builds and checks all 10 clips in memory before it writes any file. It exposes `check_clip(samples)`, which a Python unit test calls with an 8001-sample clip.
- T1 test: `firmware/test/test_sounds.c`, run by `firmware/test/Makefile`. The Makefile passes the sounds folder with `-DSOUNDS_DIR`. The test checks the exact 10 file names, an even byte count, 16000 bytes or less for each file, and a total under 200 KB.
- `audio_play()` contract (`audio.h:15-16`): "Play 16-bit PCM. Blocks until the samples are in the DMA buffers. Call from one task." The clips are 16 kHz mono s16le. The app task already calls it for tones (`audio.c:69-70`).
- Queue during a clip: link and button events post with `xQueueSend(s_events, &e, 0)` (`main.c:71`), so a full queue drops the event and does not block. In 0.5 s after an error the turn has ended, so at most a few events arrive (a button press, a `turn.start`, a `settings.update`). 32 slots cover this with a wide margin.
- ESP-IDF code has no host harness. Each T3 scenario maps to a host test (the map, the clips) or to a manual step in `firmware/README.md` with the expected serial log line (`turn <n> error: <code> sound <enum>`).

## Risks
- The player task can finish one 20 ms reply frame after `player_flush()`. The same risk exists today with the tone. A fix in the player is out of scope.
- The app task is busy for up to 0.5 s during a clip. Events queue in the 32-slot queue.
- No CI job runs the firmware host tests or the firmware build. The build phase runs them locally. A follow-up adds them to CI.

## Reconcile
`brief.md` and this file agree. One note: the brief names the getter in `link.c`, and this file keeps that design.
