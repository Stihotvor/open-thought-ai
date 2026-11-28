# QA results: role-schema-setup (issue #33)

Basis: the main session ran the whole suite (1062 passed, 84 skipped without Postgres) and all 83 integration tests on Postgres 16 (38 in test_setup_pg.py). I did not re-run anything. Status comes from reading the tests and matching them to the cases.

Test directory: /home/yevhend/claude-projects/open-thought-ai/server/tests

Abbreviations:
- PG = integration/test_setup_pg.py
- UNIT = test_db_setup.py
- CLI = test_db_setup_cli.py
- SET = test_db_setup_settings.py
- GUIDE = test_db_setup_guide.py

Test names carry no QA id in the code, so the mapping is by content.

| QA id | Status | Covering test(s) |
|---|---|---|
| QA-001 | partial | PG::test_app_dml_works_and_ddl_is_denied (all 4 DML kinds on conversation and settings only, not every migrated table) |
| QA-002 | pass | PG::test_app_dml_works_and_ddl_is_denied |
| QA-003 | pass | PG::test_app_dml_works_and_ddl_is_denied (CREATE TABLE public.x) |
| QA-004 | pass | PG::test_migrate_cycle_as_owner_without_database_create |
| QA-005 | pass | PG::test_cross_instance_denied |
| QA-006 | pass | PG::test_cross_instance_denied (reverse pair) |
| QA-007 | pass | PG::test_second_run_changes_nothing, PG::test_cli_second_run_exits_zero |
| QA-008 | pass | PG::test_two_parallel_runs |
| QA-009 | pass | PG::test_marker_absent_on_success, PG::test_marker_absent_on_failure, PG::test_marker_admin_password_absent_when_login_fails, UNIT::test_no_secrets_anywhere, SET::test_secrets_hidden_in_repr_and_str |
| QA-010 | not-automated | Coverage is a measured threshold (pytest-cov run), not a test. Not measured in this pass. |
| QA-011 | not-automated | No test runs gate.sh. It needs a machine without Docker and without OTA_TEST_DATABASE_URL. The 84 skips seen without Postgres are indirect evidence only. |
| QA-012 | partial | UNIT::test_existing_roles_are_not_created, UNIT::test_own_schema_is_not_created (fake connection). No real-Postgres case for roles present and schema missing. |
| QA-013 | partial | UNIT::test_create_from_empty, UNIT::test_existing_roles_are_not_created. No integration case that drops the schema by hand and re-runs. |
| QA-014 | pass | PG::test_foreign_owned_schema_aborts, UNIT::test_foreign_schema_owner_aborts |
| QA-015 | pass | CLI::test_invalid_device_id_exits_nonzero_without_connection, SET::test_invalid_device_id_fails (empty, 41 chars, "Dev", "d'ev") |
| QA-016 | partial | Only the 41-character rejection is tested (CLI and SET). No test covers the 40-character success path. |
| QA-017 | pass | PG::test_awkward_password_can_log_in[awkward] |
| QA-018 | pass | PG::test_awkward_password_can_log_in[injection] (also checks role postgres still exists) |
| QA-019 | pass | CLI::test_missing_password_exits_nonzero_without_connection, SET::test_missing_password_fails |
| QA-020 | pass | Same tests, parametrized over OTA_APP_DB_PASSWORD |
| QA-021 | pass | UNIT::test_no_admin_url (asserts SetupError). No check on the message text. |
| QA-022 | pass | PG::test_admin_without_createrole, UNIT::test_missing_createrole |
| QA-023 | pass | UNIT::test_superuser_passes_createrole_check. PG tests run for superuser and CREATEROLE admins per the module docstring. |
| QA-024 | partial | UNIT::test_failure_rolls_back_unlocks_and_hides_details (fake connection, rollback event). PG::test_foreign_owned_schema_aborts and PG::test_role_with_wrong_flags_aborts show no role changes on abort. No real-Postgres forced grant-step failure. |
| QA-025 | partial | UNIT::test_connect_failure_is_fixed_message (no secret in the message). The db.invalid host and the log and URL check are not exercised. |
| QA-026 | pass | PG::test_marker_admin_password_absent_when_login_fails |
| QA-027 | partial | UNIT::test_create_from_empty, PG::test_second_run_changes_nothing check the step names ("create_*"). They do not check the printed lines "role created", "schema created", "grants applied", "role exists". |
| QA-028 | pass | PG::test_rotate_passwords |
| QA-029 | pass | PG::test_rotate_passwords (second --rotate-passwords run), CLI::test_rotate_flag |
| QA-030 | pass | PG::test_app_role_settings |
| QA-031 | not-automated | Only the setting value (10s) is checked. No test runs a 15-second sleep to confirm cancellation. |
| QA-032 | pass | PG::test_later_tables_reach_the_app_role (the sequence is a serial column) |
| QA-033 | partial | UNIT::test_create_from_empty (checks the ALTER ROLE ... SET search_path DDL for the owner). No login as the owner that reads the setting. |
| QA-034 | partial | UNIT::test_create_from_empty (no grant or revoke on public is issued). PG::snapshot compares the database ACL before and after, but no test starts from PUBLIC having CREATE on public. |
| QA-035 | partial | PG::test_marker_absent_on_success runs the rotate path. PG::test_second_run_changes_nothing checks no drops. No test keeps a row and re-reads it after rotate. |
| QA-036 | pass | PG::test_role_with_wrong_flags_aborts (CREATEDB flag, not SUPERUSER), UNIT::test_role_with_other_flags_aborts |
| QA-037 | pass | PG::test_app_role_cannot_log_in_with_other_password |
| QA-038 | pass | CLI::test_entry_point_help (skips if the entry point is not installed) |
| QA-039 | not-automated | No test passes `--password` to the CLI and expects an unknown-option error. |

## Counts

- pass: 25
- partial: 10 (001, 012, 013, 016, 024, 025, 027, 033, 034, 035)
- fail: 0
- not-automated: 4 (010, 011, 031, 039)
- total: 39
