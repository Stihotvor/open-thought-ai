# Requirements: flaky timing test (issue #93)

Root cause (fact, CI run 46653177886, job 142662508914):
`server/tests/test_pipeline_latency.py::test_overhead_is_one_ms_or_less` times two real
pipelines with `time.perf_counter` and asserts that `TurnClock` adds 1 ms or less.
On a shared CI runner it measured 1.03 ms and failed. A rerun passed.
The test measures machine noise, not the code.

## Business Goals
- Developers get a green `server / check` job that fails only on real defects.
- The 1 ms overhead budget of `TurnClock` (voice-latency-report design) stays protected.
- Decided with the user: a deterministic default test plus an opt-in real-time benchmark.

## Technical Constraints
- Python, pytest, `uv run`. CI: `.github/workflows/server.yml`.
- `StageTimer` already takes an injectable `clock` (`server/src/ota_server/timing.py:34`). Use it. Add no new dependency.
- Do not widen the 1 ms bound. Do not add a rerun plugin.
- The real-time benchmark gets a `perf` pytest marker. The default run (local and CI) deselects it.

## Edge Cases
- `TurnClock` makes zero clock reads when `StageTimer` construction fails (`_safe` returns None). The test must still pass.
- A turn that ends with an error code still logs one `turn.latency` line. The clock-read count stays bounded.
- `pytest -m perf` must run the benchmark on demand.

## Failure Modes
- If a code change adds I/O, an `await`, or extra clock reads to `TurnClock`, the deterministic test fails.
- If someone runs the `perf` benchmark on a loaded machine, it can fail. This is accepted, because it is opt-in.
- An unknown `perf` marker must not warn: register it in `pyproject.toml`.

## Success Metrics
- The new default test passes 50 of 50 runs locally (`pytest --count` or a shell loop, 50 iterations).
- The `server / check` job passes 50 of 50 runs of the new test in CI (one workflow run with a 50x loop, or 50 reruns).
- The default test runtime is observed, not asserted (an assertion would bring the wall clock back).
- Clock reads are asserted exactly: per call, and as one total per real turn.
