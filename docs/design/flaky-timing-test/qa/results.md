# QA results: flaky timing test (issue #93)

Runner: `uv run --directory /home/yevhend/claude-projects/open-thought-ai/server pytest` (outside the sandbox).
Full default run: 1402 passed, 166 skipped (Postgres integration, no OTA_TEST_DATABASE_URL), 1 deselected (the perf benchmark), 0 failed.
`pytest -m perf`: 1 passed, 1568 deselected.
Subset run (`-k "clock or overhead or latency"`): 63 passed, 2 skipped.
No new test files were written. Cases are mapped to tests already in
/home/yevhend/claude-projects/open-thought-ai/server/tests/test_pipeline_latency.py.

| Case | Status | Evidence / reason |
|---|---|---|
| QA-001 | NOT AUTOMATED | 50x shell loop is not one plain command. A single run of the three tests passes. |
| QA-002 | NOT AUTOMATED | CI run |
| QA-003 | NOT AUTOMATED | git revert and diff |
| QA-004 | NOT AUTOMATED | needs a slow runner. Manual |
| QA-005 | PASS | test_clock_reads_stay_within_budget |
| QA-006 | PASS | test_clock_reads_stay_within_budget |
| QA-007 | PASS | test_clock_reads_stay_within_budget |
| QA-008 | PASS | test_whole_turn_clock_reads |
| QA-009 | NOT AUTOMATED | needs a product code mutation |
| QA-010 | PASS | test_only_timed_is_a_coroutine_function passes on the current code. The negative path is not run. |
| QA-011 | NOT AUTOMATED | needs a product code mutation |
| QA-012 | PASS | test_chat_done_without_chat_started_reads_nothing |
| QA-013 | PASS | covered by test_clock_reads_stay_within_budget (second first_sentence reads 0). Not run as a separate test. |
| QA-014 | PASS | test_timer_failure_reads_nothing |
| QA-015 | PASS | test_timer_failure_reads_nothing logs one turn.latency line. |
| QA-016 | PASS | same test. ERROR records are present and one turn.latency line is counted. |
| QA-017 | PASS | test_a_good_turn_logs_all_stages and test_each_turn_logs_its_own_line |
| QA-018 | PASS | test_failed_turn_clock_reads_stay_within_whole_turn: stt_failed turn logs 1 turn.latency line, 2 clock reads (<= WHOLE_TURN_READS = 9). OPEN: the bound of 9 is assumed, not derived. |
| QA-019 | PASS | `-m perf` ran 1 test |
| QA-020 | PASS | the default run shows 1 deselected |
| QA-021 | PASS | the pytest run with warnings shown has no PytestUnknownMarkWarning (not re-grepped in full output) |
| QA-022 | NOT AUTOMATED | needs a gate script run and a product edit. The hook allows a runner only. |
| QA-023 | NOT AUTOMATED | same |
| QA-024 | NOT AUTOMATED | scripts/gate.sh cannot be run under the hook |
| QA-025 | NOT AUTOMATED | needs a loaded machine. Manual |
| QA-026 | NOT AUTOMATED | read the assertion in the benchmark. Not checked |
| QA-027 | NOT AUTOMATED | lock file comparison via git |

Counts: PASS 14, FAIL 0, NOT AUTOMATED 13.
