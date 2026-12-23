# Abort timing (owner, by hand)

A press during a reply must stop the sound in 300 ms or less, counted from button release.
**The tests measure only the server. Only a real device can prove the 300 ms goal.**

## Measured and derived times

| Time | Value | Label |
|---|---|---|
| Abort to `turn.start`, server in process | See the next table. It is not the 300 ms metric. | test |
| Audio left in the DMA after a press | About 90 ms, plus at most one 20 ms chunk | calculated |
| Button debounce | 20 to 30 ms after a clean release, plus contact bounce. This replaces the 30 to 40 ms estimate of 2026-11-16 in the [delivery plan](../delivery-plan.md). | calculated |
| Press event to silence, echo mode, old firmware | 95 to 98 ms | board, 2026-11-16 |
| Press event to silence, echo mode, 9 valid of 10 barge-ins | Median 95 ms, range 91 to 116 ms | board, 2026-12-23 |
| Release to silence, current firmware, real reply | No value yet | needs a device |
| Finger down to silence | No value yet. Use a sound recorder also. | needs a device |
| Press event to `turn.start` over Wi-Fi, echo mode, 10 barge-ins | Median 58 ms, range 42 to 474 ms | board, 2026-12-23 |

### Board run of 2026-12-23

A temporary firmware made the button events, because no person was at the board. It also ran without the display. The audio, link and timing code was the code of `main`.

- The run discards one silence value of 11 ms (an audio gap) and does not repeat it.
- The highest silence value is 116 ms. The calculated maximum is 110 ms. The cause of the 6 ms is not known.
- The run has no debounce, no real button and no voice reply. The board procedure below is still necessary.

### Server values (test)

50 aborts for each blocked step, with a fake endpoint. Machine: Intel Core i7-7700HQ, 8 threads, Linux, Python 3.14. Date: 2026-12-23.

| Blocked step | Median | Maximum |
|---|---|---|
| STT | 0.12 ms | 0.26 ms |
| Chat | 0.14 ms | 0.56 ms |
| TTS call | 0.14 ms | 0.64 ms |
| TTS decode | 0.13 ms | 0.25 ms |

The load of the machine changes these values. A second run on the same day, with other tests in parallel, gave a maximum of 4.32 ms.

To measure again, run this from the repo root:

```bash
uv run --directory server pytest -m perf -s tests/test_abort_timing.py
```

## Targets and settings

These numbers are targets or settings. They are not measurements.

| Number | Meaning |
|---|---|
| 300 ms | Target: button release to silence |
| 40 ms | Debounce allowance of the pass limit |
| 260 ms | Pass limit for the logged value: 300 - 40 (debounce allowance) |
| 70 ms | Lowest valid value: 90 (full DMA) - 20 (one chunk that the player has not written yet) |
| 100 ms | Limit of the perf test |
| 500 ms | Log window of the firmware |
| 6 turns per minute, one turn per 10 s | Server limit (`OTA_TURNS_PER_MINUTE`) |

## Board procedure

Before the start:
1. Flash the current firmware. See [Flash the device](user-guide.md#flash-the-device).
2. Set `OTA_PIPELINE=voice` in `.env` (the server default is `echo`). See [Restart after a settings change](user-guide.md#restart-after-a-settings-change).
3. Open the serial monitor: `idf.py -p /dev/ttyACM0 monitor`. See [firmware/README.md](../../firmware/README.md).

One cycle:
1. Press the button.
2. Ask for a long answer.
3. Press the button.
4. Wait for the sound.
5. Press the button briefly while you hear the sound.

Step 5 is the barge-in. It also starts the next turn. Start the next cycle at step 2.

Do 10 barge-ins. Start at most one turn per 10 s.

After each barge-in, read these lines on the serial monitor. Their order can change:

```
barge-in: press to silence N ms (+ debounce)
barge-in: press to turn.start T ms (+ debounce)
```

- Pass: each N is 260 ms or less.
- A `still playing after 500 ms` line is a failure.
- Discard and repeat each N below 70 ms. The full DMA holds 90 ms, so the press hit an audio gap. The firmware logs no gap warning after a barge-in. Confirm the 70 ms on the board.
- An N near 260 ms does not prove 300 ms, because N does not include the event queue wait.
- T has no limit. Record the median and the maximum in the first table. T includes the Wi-Fi time in both directions and the server time. Like N, it does not include the event queue wait of the press.
- No T line: `turn.start` did not come, or you pressed the button again before it came.

Optional: put a sound recorder near the board. It gives the time from the click of the button.
