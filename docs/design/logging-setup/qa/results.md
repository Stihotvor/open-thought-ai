# QA results: logging setup (issue #85)

Date: 2026-12-22. Branch: `feat/85-logging-setup` (as given by the caller).

Totals: 16 pass, 4 partial, 0 fail, 0 not-automated.

Full run: `server/.venv/bin/pytest -p no:cacheprovider server/tests -q --cov=ota_server`:
1646 passed, 1 failed, 177 skipped, 1 deselected, coverage 98 %.

Test files are under `/home/yevhend/claude-projects/open-thought-ai/server/tests/`.
`qa` is `test_qa_logging.py`, `unit` is `test_logsetup.py`, `secrets` is `test_log_secrets.py`.

| Case | Status | Evidence or reason |
|---|---|---|
| QA-001 | pass | qa `test_qa_001_009_server_default_text_lines` (real server process) |
| QA-002 | pass | qa `test_qa_002_level_any_case_with_library_floors` |
| QA-003 | pass | qa `test_qa_003_error_level_filters` |
| QA-004 | pass | qa `test_qa_004_fifty_records_parse_as_json` |
| QA-005 | pass | unit `test_traceback_without_the_exception_message` |
| QA-006 | partial | qa `test_qa_006_long_chain_and_cycle_in_text`: the fixed line, the 20 error limit and the absent secret pass. The case says the output **ends** with the fixed line. It does not: `logsetup.py` writes the line where the older part of the chain is cut, which is before the newer errors. The test does not assert the position. `decision.md` asks only for a fixed line. The owner should decide whether the case or the code is wrong. |
| QA-007 | pass | qa `test_qa_007_multi_line_library_message` |
| QA-008 | pass | qa `test_qa_008_app_created_twice` |
| QA-009 | pass | qa `test_qa_001_009_server_default_text_lines[qa_009_empty]` |
| QA-010 | pass | qa `test_qa_010_bad_value_stops_a_cli` (calls each `main()` in process), `test_qa_010_bad_value_stops_the_server` |
| QA-011 | pass | qa `test_qa_011_record_that_cannot_be_formatted` |
| QA-012 | partial | secrets `test_db_setup_reads_log_settings_from_the_environment_only` checks that the loader gets no env file. No `.env` file is created, so the Given of the case and the text output are not reproduced. |
| QA-013 | pass | qa `test_qa_013_latency_run_as_module` (module run as `__main__`, stubbed providers) |
| QA-014 | pass | secrets `test_startup_refused`, `test_other_lifespan_failure`, `test_no_secret_in_a_create_app_failure`, `test_cli_failure_has_no_secret`, `test_failed_retention_phase`, `test_latency_run_config_error`, `test_latency_run_turn_failure`, `test_logged_exception_has_no_secret` |
| QA-015 | pass | qa `test_qa_015_bad_proxy_list_stops_the_server` |
| QA-016 | pass | qa `test_qa_016_schema_mismatch_is_logged` (fake database connection, not PostgreSQL) |
| QA-017 | pass | qa `test_qa_017_access_log_stays_off` |
| QA-018 | pass | `test_compose.py` `test_log_variables_reach_all_three_services`, and `docker compose config` shows both values for the three services. Added after the first QA run |
| QA-019 | partial | `test_compose.py` `test_log_variables_are_documented` checks the names and the link. The Alloy example was not run |
| QA-020 | partial | No `basicConfig` in `server/src` (secrets `test_no_other_logging_setup`), coverage 98 %. The gate did not fully pass here: one test fails (below). ruff and mypy were not run, because the hook allows only test runners. |

## Failing test

`/home/yevhend/claude-projects/open-thought-ai/server/tests/test_compose.py:210`
`test_compose_config_is_valid`:

```
AssertionError: open /home/yevhend/claude-projects/open-thought-ai/.env: permission denied
```

This is the known sandbox limit, not a product fault.

## Skipped

The 177 skipped tests include the PostgreSQL integration tests (`OTA_TEST_DATABASE_URL` is not set).
