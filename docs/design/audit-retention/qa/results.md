# QA results: audit-retention (issue #97)

Run: full suite on a throw-away Postgres 16 container, 2026-12-07. Before the extra QA tests: 1537 passed, 0 failed, 1 skipped, coverage 97.27%. The 13 extra QA tests (`test_qa0xx_*` in `server/tests/integration/test_audit_retention_pg.py`) were then run on the same container: 26 of 26 passed in that file. Lint, format and types are clean.

Summary: 31 cases. pass 24, partial 6, fail 0, not-automated 1.

Files: PG = `server/tests/integration/test_audit_retention_pg.py`. U = `server/tests/test_audit_retention.py`. M = `server/tests/test_audit_retention_migration.py`.

| Case | Status | Evidence |
|---|---|---|
| QA-001 | pass | PG `test_old_rows_are_deleted_and_newer_stay`, `test_qa001_old_rows_deleted_through_the_run` |
| QA-002 | pass | PG `test_batch_sizes_by_direct_calls` (1500 rows: 500, 500, 500, 0), U `test_batches_end_on_a_short_batch` |
| QA-003 | pass | PG `test_second_run_deletes_zero` |
| QA-004 | pass | PG `test_setup_migrate_setup_keeps_writes_revoked` (3 of 3 refused with sqlstate 42501), `tests/integration/test_migration_0003.py` |
| QA-005 | pass | PG `test_floor_keeps_rows_younger_than_30_days` (CHECK dropped, rows of 29 days stay) |
| QA-006 | pass | PG `test_qa006_empty_table` |
| QA-007 | pass | PG `test_batch_sizes_by_direct_calls` (500 rows: 500, 0) |
| QA-008 | pass | PG `test_batch_sizes_by_direct_calls` (501 rows: 500, 1, 0) |
| QA-009 | pass | PG `test_strict_cutoff` (the row at the cutoff stays, a row 1 ms older goes) |
| QA-010 | pass | PG `test_qa010_setting_changed_between_runs` |
| QA-011 | pass | PG `test_qa011_settings_row_missing`, U `test_missing_settings_row_is_skipped` |
| QA-012 | pass | PG `test_qa012_order_by_time_not_id` |
| QA-013 | pass | PG `test_qa013_two_concurrent_runs`. A run that loses the lock returns busy: the test allows ok or busy, then a sweep run, and checks 1500 deleted in total with 0 left and no failure |
| QA-014 | not-automated | No test inserts a row while a run is in progress. The design has no lock between INSERT and the purge (the delete uses `FOR UPDATE SKIP LOCKED` on old rows only). A timing test would be flaky. Risk: low |
| QA-015 | pass | PG `test_qa015_crafted_batch_arguments`, U `test_batch_is_clamped_to_1_500` |
| QA-016 | pass | PG `test_qa016_conversation_and_audit_phases` |
| QA-017 | partial | The 10 s timeout and the halving of the batch are covered for the shared loop in `tests/test_retention.py` with fakes. No real statement timeout on Postgres, and no test of the next run after a failure |
| QA-018 | partial | `tests/test_retention_loop.py` tests that a crash is logged and the loop goes on. Nobody stops a real Postgres |
| QA-019 | pass | PG `test_setup_migrate_setup_keeps_writes_revoked`, `tests/test_db_setup.py` `test_revoke_audit_writes_when_table_exists` |
| QA-020 | pass | PG `test_qa020_migration_without_app_role` |
| QA-021 | pass | PG `test_qa021_function_dropped` (conversation result stays, audit phase reports failed) |
| QA-022 | pass | PG `test_thief_lowering_the_setting_keeps_young_rows` |
| QA-023 | pass | PG `test_qa023_setting_range`, M `test_check_range_30_to_3650` |
| QA-024 | pass | PG `test_qa024_default_is_365` |
| QA-025 | pass | PG `test_dry_run_deletes_nothing`, U `test_dry_run_is_one_select_no_lock`, `tests/test_retention_cli.py` `test_audit_line_follows_the_conversation_line` |
| QA-026 | partial | U `test_other_error_logs_class_name_only` and `test_finish_line_has_phase_audit` check the log text. No test seeds an IP address and a `detail` value and then reads the logs |
| QA-027 | pass | `tests/test_retention_cli.py` `test_audit_runs_when_the_conversation_phase_failed`, `test_exit_1_when_the_audit_phase_failed`; `tests/test_retention_loop.py` `test_audit_phase_runs_when_the_conversation_phase_crashes` |
| QA-028 | partial | U `test_200_batch_cap_is_ok_and_logs_capped` with fakes. Not run on 150000 real rows (cost) |
| QA-029 | partial | PG `test_downgrade_then_upgrade` checks the function and the column after each step. It does not read the value 365 after the upgrade |
| QA-030 | partial | U `test_sqlstate_42501_logs_no_execute_right` and `test_sqlstate_42883_logs_function_missing` with a fake error. No real revoked EXECUTE on Postgres and no check of the next daily run |
| QA-031 | pass | PG `test_qa031_other_role_cannot_execute`, `test_public_has_no_execute_and_app_role_has` |

## Gate notes
- The global `security` step (bandit) fails on two LOW findings: `server/src/ota_server/db/setup.py:47` (B101, an `assert`) and `server/src/ota_server/web/page_auth.py:36` (B105). Both lines exist on `origin/main`. The change adds no finding. The project `gate.sh` has no security step.
- No `fail` case.
