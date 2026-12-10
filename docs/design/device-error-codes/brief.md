# Brief: a distinct local sound per error code (issue #25)

Size: M. The change touches the firmware and its docs. No server change, and no change to the wire protocol.

## Overview
The server already sends `error {turn, code}` for 9 codes. The device drops the code and plays one 330 Hz beep in `turn_failed()`. This change keeps the code and plays one recorded earcon per code from flash.

## Analysis
- `link.c` reads `code` only to log it and to detect `too_many_turns`. The handler gets `(LINK_ERROR, turn)`, so `main.c` cannot tell the codes apart.
- `audio_play()` already plays 16 kHz 16-bit PCM from the app task (the tones use it). A clip from flash can use the same call.
- `proto.c` holds pure protocol helpers with host tests. A code-to-clip map fits there.
- ESP-IDF can embed binary files with `EMBED_FILES` in `idf_component_register`, and exposes `_binary_<name>_start` and `_end` symbols.
- The CI workflow `server.yml` does not run the firmware host tests.

## Goals vs. Non-Goals
Goals:
- One distinct earcon per code, plus a fallback for an unknown code.
- Clips made by a committed, repeatable script.
- A host test for the code-to-clip map and for the clip files.

Non-Goals:
- Spoken clips or per-language clips.
- A different face per code (the protocol row says "a face per code", but the user chose sound only for this issue).
- Server changes, or new error codes.
- Firmware build in CI (see Key Decisions).

## Alternatives Weighed
1. **Raw PCM files embedded with `EMBED_FILES` (recommended).** The script writes `firmware/main/sounds/<code>.pcm` (16 kHz, s16le, mono). CMake embeds them. A table in a new `sounds.c` maps the enum to start and end pointers. Trade-off: about 32 KB per second of clip, no compression. Fails when clips get long or many (for example 27 spoken clips), which is a non-goal.
2. **Generated C arrays (`sounds_data.c`).** The script writes one C file with `static const int16_t` arrays. No CMake change. Trade-off: a large generated C file in the diff, and slow review. Fails when a reviewer must check a clip: the diff is unreadable.
3. **Clips in a separate SPIFFS or raw data partition.** Flash the clips once, read them at run time. Trade-off: a partition table change, a second flash step, and a run-time read error path. Fails when the app and the clips get out of step after a reflash of the app only.
4. **Synthesize the earcons on the device at run time.** Extend `audio_tone()` to play note sequences. Trade-off: no flash cost, but this is not "recorded clips", which the user chose.

## Review notes
Goldfish pass (egm-design, egm-zoom-out, egm-codebase-details): 1 Blocker, 7 Majors. All fixed above, except two that are contested:
- Make `player_flush()` wait: contested. The risk is at most one 20 ms frame, and it exists today. A change to the player is out of scope.
- Re-open alternative 4: contested. The user chose recorded clips.

## Key Decisions & Staging for Next Steps
- Pick alternative 1. It keeps the build simple, keeps the clips reviewable as audio files, and needs no partition change.
- Map codes in `proto.c`: `proto_error_sound(const char *code)` returns an `error_sound_t` enum, with `SOUND_UNKNOWN` for NULL or an unknown code.
- The code reaches `main.c` through a getter. The handler argument stays the turn, because `main.c` uses it to drop errors of old turns. `link.c` stores the sound of the last `error` message, and `turn_failed()` reads `link_error_sound()`. The `too_many_turns` path (`LINK_REFUSED`) reads the same getter.
- Each clip is 0.5 s or shorter: 10 clips x 16 KB = 160 KB, under the 200 KB budget. A host test checks each length and the total.
- The clip plays on the app task, like today's 200 ms tone. 0.5 s keeps the wait short. The 32-slot event queue holds the events that arrive during the clip.
- Keep `player_flush()` before the clip, as today. The player task can still finish one 20 ms frame after the flush. This risk exists today with the tone, and the decision records it.
- One `ESP_LOGW` per error: the turn, the raw code (truncated) and the sound.
- Each embedded clip has an even byte count. The generator checks it, and a host test checks it again.
- Alternative 4 is out because the user chose recorded clips (answer of 2026-12-10).
- Follow-up (recommendation, not in scope): add the firmware host tests to CI. Today no CI job runs `make -C firmware/test`.
