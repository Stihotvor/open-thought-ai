# Brief: flaky timing test (issue #93)

Size: S. One test file, two `pyproject.toml` keys (`markers`, `addopts`), one CI line. No production code change.

## Overview
`test_overhead_is_one_ms_or_less` compares the wall-clock time of two real pipelines.
On a shared CI runner the noise is larger than the 1 ms budget, so the test fails at random.
We replace it with a deterministic test and keep the real-time check as an opt-in benchmark.

## Analysis
- The test lives at `server/tests/test_pipeline_latency.py:198`. It uses `time.perf_counter` through `fastest_turn`.
- `TurnClock` (`server/src/ota_server/pipeline.py:111`) builds two `StageTimer` objects in `__init__` (lines 121-122) and one more per `timed` call with a stage name (line 154).
- `StageTimer` (`server/src/ota_server/timing.py:31`) reads the time only through its `clock` argument, default `time.perf_counter`.
- So the cost of `TurnClock` per turn is a fixed number of clock reads plus dict writes. Its sync methods have no I/O and no `await`. `timed` is `async def` by design: it awaits the step it times.
- The real risk the budget guards against is a change that adds I/O, an `await`, or many clock reads. A count of clock reads catches that deterministically.

## Goals vs. Non-Goals
Goals:
- The default test run has no wall-clock assertion for `TurnClock` overhead.
- A deterministic test fails if a `TurnClock` call reads the clock more than its budget, or if a sync `TurnClock` method (all except `timed`) becomes a coroutine.
- The test asserts that `log()` emits exactly one record, to cover a slow-log regression.
- The real-time 1 ms benchmark stays runnable with `pytest -m perf`.

Non-Goals:
- Changing `TurnClock`, `StageTimer`, or the 1 ms budget.
- Fixing other slow or skipped tests.
- Adding a perf job to CI.

## Alternatives Weighed
1. **Count clock reads with a fake clock; move the benchmark behind a `perf` marker.**
   Mechanism: monkeypatch `pipeline_module.StageTimer` with a factory that builds `StageTimer(counting_fake)`. The default argument is bound at definition time, so patching `time.perf_counter` would not work. Call each `TurnClock` method once and assert its own read budget: `__init__` 1, `mark` 1, `chat_started` 1, `first_sentence` 1 (0 on the second call), `chat_done` 1, `first_audio` 1, `timed(stage)` 2, `timed(None)` 0. Per-call budgets do not break when a new stage is added to the pipeline. Mark the old test `@pytest.mark.perf` and deselect `perf` in `addopts`.
   Trade-off: the default run no longer proves the real 1 ms number. It proves the work stays constant.
   Fails when: a change adds cost that does not read the clock (for example a slow log call). The opt-in benchmark still catches that on demand.
2. **Fake clock only, delete the benchmark.**
   Mechanism: as option 1, but remove the real-time test.
   Trade-off: less code. Nothing measures the real overhead any more.
   Fails when: a non-clock cost grows. Nobody would see it. The user rejected this option.
3. **Keep the wall-clock test in CI with a rerun plugin or a wider bound.**
   Mechanism: `pytest-rerunfailures` or a 5 ms bound.
   Trade-off: smallest diff. It hides noise instead of removing it and adds a dependency.
   Fails when: runner load spikes on two runs. The issue forbids this option.

## Key Decisions
- Choose option 1 (decided with the user in requirements).
- Inject the fake through the existing `clock` parameter of `StageTimer`. Add no production seam.
- Register the `perf` marker and deselect it by default with `addopts = "-m 'not perf'"`. `pytest -m perf` overrides it.
- Read budgets are per call, not one global N. A new pipeline stage does not change them.
- CI keeps the benchmark alive with `pytest -m perf --collect-only -q` in `gate.sh`. It imports and collects the benchmark but does not time it.
- `gate.sh` calls `pytest` with no `-m`, so the new `addopts` applies in CI and locally.
- Contested: "50 of 50 in CI is excessive". The issue sets it as the done condition, so it stays. One CI run with a 50x loop on the new test meets it.
