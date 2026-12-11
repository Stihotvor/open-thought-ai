# QA cases: flaky timing test (issue #93)

### QA-001 Default clock-read test passes 50 of 50 locally
- Covers: Success Metric 1, T1
- Type: performance
- Given the server test suite on a developer machine, and the three new tests selected (clock reads, timer failure, whole turn)
- When the developer runs them 50 times in a shell loop
- Then all 50 runs pass (50 of 50, 0 failures)

### QA-002 Default clock-read test passes 50 of 50 in CI
- Covers: Success Metric 2, T2
- Type: performance
- Given one temporary CI step on the check job that runs the three new tests 50 times
- When the "server / check" job runs on the branch
- Then the job is green and its log shows 50 passing iterations

### QA-003 Temporary CI loop step is removed before merge
- Covers: T2
- Type: functional
- Given the temporary 50x loop commit has a green run
- When the commit is reverted
- Then the workflow file has no difference from the state after T1

### QA-004 Runtime is observed, not asserted
- Covers: Success Metric 3
- Type: functional
- Given the default run of the three new tests
- When a test run takes 5 s on a slow runner instead of 0.1 s
- Then no test fails because of the elapsed time

### QA-005 Clock reads per call are exact
- Covers: Success Metric 4
- Type: functional
- Given a counting clock at 0 reads and a new TurnClock
- When the calls run in order: init, mark, chat_started, first_sentence, first_sentence, chat_done, first_audio, first_audio
- Then the reads per call are 1, 1, 1, 1, 0, 1, 1, 0

### QA-006 Timed call reads the clock twice only when named
- Covers: Success Metric 4
- Type: functional
- Given a counting clock and a coroutine that returns 1
- When timed("tts1", coroutine) runs, and then timed(None, coroutine) runs
- Then the first call adds exactly 2 reads, the second adds 0, and both return 1

### QA-007 Fail, closed and log read no clock
- Covers: Success Metric 4
- Type: functional
- Given a counting clock and a TurnClock that has run init and mark
- When fail, closed and log are each called once
- Then each call adds 0 reads

### QA-008 Whole real turn reads the clock an exact number of times
- Covers: Success Metric 4
- Type: functional
- Given one real voice turn with the counting clock, text "hello" and one reply sentence
- When the turn runs to the end
- Then the total reads equal the fixed number (about 9, measured once on current code)

### QA-009 Extra clock read in the pipeline fails the test
- Covers: Failure Mode 1
- Type: failure
- Given the whole-turn test with the fixed total
- When a developer adds one more clock read to the turn path
- Then the whole-turn test fails

### QA-010 Added await in TurnClock fails the test
- Covers: Failure Mode 1
- Type: failure
- Given the check that only timed is a coroutine function
- When a developer makes mark an async function
- Then the test fails

### QA-011 Added clock read in a TurnClock call fails the test
- Covers: Failure Mode 1
- Type: failure
- Given the per-call read budget
- When a developer adds a file write plus a second clock read to chat_started
- Then the test fails because chat_started reads 2, not 1
- OPEN: I/O that does not read the clock is not caught by the default run (accepted gap in decision.md). Only the perf benchmark sees it.

### QA-012 Chat done without chat started reads nothing
- Covers: Edge Case (decision step 3 extra case)
- Type: edge
- Given a new TurnClock and a counting clock at 0 after init
- When chat_done is called with no earlier chat_started
- Then 0 reads are added

### QA-013 Repeated first_sentence reads once
- Covers: negative case, repeated action
- Type: edge
- Given a TurnClock where first_sentence has been called once
- When first_sentence is called a second and third time
- Then both extra calls add 0 reads

### QA-014 Timer construction failure reads no clock
- Covers: Edge Case 1
- Type: edge
- Given the timer factory raises RuntimeError on construction
- When init, mark, chat_started, first_sentence, chat_done, first_audio, fail and closed are called
- Then every call returns without an error and the counting clock shows 0 reads

### QA-015 Timer failure still logs one turn.latency line
- Covers: Edge Case 1
- Type: failure
- Given the timer factory raises RuntimeError
- When log is called once
- Then exactly 1 record starting with "turn.latency" is emitted

### QA-016 Internal error records are not counted as latency lines
- Covers: decision step 5
- Type: edge
- Given the timer factory raises RuntimeError, so ERROR records exist in the log
- When the test counts records that start with "turn.latency"
- Then ERROR records are ignored and the count is 1

### QA-017 Normal log emits exactly one turn.latency line
- Covers: decision step 5
- Type: functional
- Given a normal TurnClock after a full call sequence
- When log is called once
- Then exactly 1 record starting with "turn.latency" appears

### QA-018 Error-code turn logs one line with bounded reads
- Covers: Edge Case 2
- Type: edge
- Given a real turn that ends with the error code "stt_failed"
- When the turn finishes
- Then exactly 1 turn.latency line is logged and the total reads do not exceed the whole-turn total (9)
- OPEN: the requirements give no number for the bound on an error turn. The case assumes the success-turn total.

### QA-019 Perf benchmark runs on demand
- Covers: Edge Case 3
- Type: functional
- Given the server project
- When a developer runs `pytest -m perf`
- Then test_overhead_is_one_ms_or_less runs and no other test runs

### QA-020 Default run deselects the benchmark
- Covers: Technical Constraints (perf marker)
- Type: functional
- Given the server project
- When a developer runs `pytest` with no marker option, locally or in CI
- Then test_overhead_is_one_ms_or_less is shown as deselected

### QA-021 No unknown marker warning
- Covers: Failure Mode 3
- Type: failure
- Given the perf marker on the benchmark
- When the default run finishes
- Then the output has 0 PytestUnknownMarkWarning lines

### QA-022 Gate fails when the benchmark loses its marker
- Covers: Business Goal 2, decision step 10
- Type: failure
- Given the benchmark has its perf marker removed
- When the gate script runs its perf collect-only line
- Then the line lists 0 tests and the gate exits non-zero
- OPEN: the requirements do not say that collect-only exits non-zero on 0 selected tests. The build must confirm this.

### QA-023 Gate fails when the benchmark does not import
- Covers: decision step 10
- Type: failure
- Given the benchmark module has a syntax error
- When the gate script runs
- Then the gate exits non-zero

### QA-024 Gate passes on the finished change
- Covers: T1
- Type: functional
- Given the finished T1 change
- When scripts/gate.sh runs
- Then it exits 0

### QA-025 Benchmark may fail on a loaded machine
- Covers: Failure Mode 2
- Type: failure
- Given a machine at 100% CPU load
- When a developer runs `pytest -m perf` and it reports 1.03 ms
- Then the failure shows only in the perf run, and the default run stays green

### QA-026 Benchmark keeps the 1 ms bound
- Covers: Technical Constraints (do not widen)
- Type: functional
- Given the benchmark with its original body
- When a developer reads its assertion
- Then the limit is still 1 ms, not 2 ms or more

### QA-027 No new dependency and no rerun plugin
- Covers: Technical Constraints
- Type: security
- Given the lock file and dependency list before the change
- When the change is compared with them
- Then 0 packages are added
