# Decision: flaky timing test (issue #93)

## Overview
`test_overhead_is_one_ms_or_less` asserts a wall-clock difference of 1 ms between two real pipelines.
Runner noise is larger than that, so `server / check` fails at random (PR #90, job 142662508914: 1.03 ms).
We replace the default check with a deterministic clock-read budget and keep the timing benchmark opt-in.

## Goals and Non-Goals
Goals:
- No wall-clock assertion on `TurnClock` overhead in the default run.
- A deterministic test pins the clock reads of each `TurnClock` call and the one `turn.latency` record of `log()`.
- `pytest -m perf` still runs the 1 ms benchmark. CI collects it so it cannot rot silently.

Non-Goals:
- No change to `TurnClock`, `StageTimer`, or the 1 ms budget.
- No new dependency. No rerun plugin. No CI perf job.

## Technical Plan
1. Add a counting fake clock to the test module. Patch `pipeline_module.StageTimer` with a factory `lambda: StageTimer(fake)`. The default argument of `StageTimer` is bound at definition time, so this is the only seam that works without production changes.
2. `CountingClock`: a class with a `calls: int` counter. `__call__` increments it and returns `float(self.calls)`. One shared instance per test. Each assertion compares the `calls` delta of one call.
3. New test `test_clock_reads_stay_within_budget`, a fixed call order with a read budget for each call:
   `__init__` 1, `mark` 1, `chat_started` 1, `first_sentence` 1, `first_sentence` 0, `chat_done` 1, `first_audio` 1, `first_audio` 0, `timed("tts1", <coroutine returning 1>)` 2, `timed(None, ...)` 0, `fail` 0, `closed` 0, `log` 0. The async calls run with `asyncio.run`.
   Extra case: `chat_done` on a new clock without `chat_started` reads 0.
4. Same test: `inspect.getmembers(TurnClock, inspect.isfunction)` minus `timed` holds no coroutine function, and `timed` is one.
5. Same test: `log()` emits exactly one record whose message starts with `turn.latency` (existing `lines(caplog)` helper). `_safe` ERROR records do not count.
6. New test `test_timer_failure_reads_nothing`: the factory is `def boom() -> StageTimer: raise RuntimeError`. Each call above returns without error with 0 reads, and `log()` still emits one `turn.latency` line.
7. New test `test_whole_turn_clock_reads`: run one real turn of `VoicePipeline` (the `drain` helper) with the counting clock. Assert the exact total. The build step measures the value once on today's code and fixes it in the test (estimate 9). A new clock call in the pipeline then fails the test on purpose, and the author updates the number.
8. Mark `test_overhead_is_one_ms_or_less` with `@pytest.mark.perf`. Keep its body.
9. `pyproject.toml`: register `markers = ["perf: real-time benchmark, opt-in"]` and set `addopts = "-m 'not perf'"`.
10. `gate.sh`: add, after the pytest line, `uv run --locked pytest -m perf --collect-only -q`. It fails if the benchmark stops importing or loses its marker.

Recommendation: alternative 1. Reason: it removes the noise, adds no dependency, and keeps the real measurement on demand.
It gives up: the default run no longer proves the real 1 ms number. A cost that does not read the clock is caught only by `pytest -m perf`.

## Alternatives Considered
1. **Read budget with a fake clock, plus an opt-in `perf` benchmark.** Chosen with the user.
2. **Fake clock only, delete the benchmark.** Less code, but nothing measures real overhead. The user rejected it.
3. **Keep the wall-clock test with a rerun plugin or a wider bound.** It hides noise and adds a dependency. The issue forbids it.

## Detailed Implementation
- `server/tests/test_pipeline_latency.py` (Modify): add `CountingClock`, the factory patch (`monkeypatch.setattr(pipeline_module, "StageTimer", ...)`), and the three tests of steps 3-7, with full type hints for mypy. Mark the old benchmark `perf`. Reason: the root cause lives in this test.
- `server/pyproject.toml`: add `markers` and `addopts` under `[tool.pytest.ini_options]`. Reason: deselect `perf` everywhere, with no unknown-marker warning. `gate.sh` passes no `-m`, so `addopts` applies in CI.
- `server/scripts/gate.sh`: add the `perf` collect-only line. Reason: the opt-in benchmark must not rot.

Validation (verify phase):
- Local: run the new test 50 times in a shell loop. All pass.
- CI: one temporary commit adds a step to the `check` job in `.github/workflows/server.yml` (not `gate.sh`, so the pre-push hook stays fast). It runs the three new tests 50 times. After a green run, `git revert <sha>` removes it before merge.
- Contested: "drop the CI loop". The issue sets 50 CI passes as its done condition.
- No wall-clock assertion anywhere in the default run. Runtime is an observation only.
