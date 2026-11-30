# QA results: backup script and restore test (issue #34)

Run: 2026-11-30. Unit suite: 1158 passed, coverage 96.6%. Integration suite: 103 passed on throw-away containers (Postgres 16, `pg_dump`/`pg_restore`/`psql` 17.12, Qdrant v1.15.0). The integration run needed three fix rounds. Each round found a real defect (see `decision.md`, "After the real run").

Counts (72 cases): pass 46, partial 15, fail 0, not-automated 11.

Test files (under `server/tests/`): BK `test_backup.py`, BS `test_backup_settings.py`, CLI `test_backup_cli.py`, RC `test_restore_check.py`, RCLI `test_restore_cli.py`, QD `test_qdrant.py`, MIG `test_db_migrate.py`, PG `integration/test_backup_pg.py`, QI `integration/test_backup_qdrant.py`, PM `integration/test_premigration_pg.py`, RP `integration/test_restore_pg.py`.

## pass
- QA-001, QA-002, QA-003: PG::test_restore_round_trip.
- QA-004: QI::test_snapshot_and_restore_round_trip (25 points).
- QA-005, QA-006: RC::test_guard_refuses[no-marker].
- QA-007: RP::test_refuses_an_existing_target_and_keeps_it, RC::test_guard_refuses_existing_target.
- QA-008: RC::test_never_drops_foreign_name.
- QA-010: RP::test_restore_check_end_to_end, RC::test_drops_only_own_database.
- QA-012: RC::test_qdrant_uses_only_test_url, RC::test_qdrant_refuses_bad_url, QI::test_refuses_the_production_url_and_creates_nothing.
- QA-013: BK::test_no_secret_leaks, PG::test_marker_secret_is_absent_everywhere, QI::test_failure_leaks_no_key_or_url, QD::test_key_only_in_header, CLI::test_no_secrets_in_log.
- QA-014: RC::test_no_secrets_anywhere, RC::test_connect_failure_is_fixed.
- QA-015, QA-016, QA-018: BK::test_command_and_env, PG::test_app_role_dump_holds_everything.
- QA-017: BK::test_unknown_url_option_fails_before_any_dump.
- QA-019: PG::test_role_timeouts_of_1ms_do_not_break_the_dump.
- QA-021: BK::test_old_client_stops. QA-022: BK::test_newer_client_is_fine and the PG tests (real client 17, server 16).
- QA-023: PG::test_app_role_dump_holds_everything. QA-024: PG::test_missing_grant_fails_loudly.
- QA-025: RP::test_recovery_path_with_ota_db_setup.
- QA-026: RC::test_compare_mismatch_shows_count_diff. QA-027: QI::test_restore_check_end_to_end, RC::test_qdrant_count_mismatch.
- QA-028: BK::test_empty_or_missing_schema_raises.
- QA-030: QD::test_snapshot_calls, CLI::test_success. QA-031: CLI::test_zero_collections_is_success.
- QA-034: CLI::test_no_qdrant_url. QA-035: QI::test_snapshot_and_restore_round_trip. QA-036: QD::test_server_copy_deleted_on_download_failure. QA-037: QD::test_key_only_in_header.
- QA-038: BK::test_failed_dump_leaves_no_file. QA-040: BK::test_missing_pg_dump_binary_fails. QA-042: BK::test_modes_and_dir_created.
- QA-043, QA-044: CLI::test_invalid_device_id, BS::test_invalid_device_id_is_rejected.
- QA-045: BK::test_prune_keeps_newest_and_other_files. QA-048: BK::test_failed_run_does_not_prune.
- QA-049: PM::test_non_empty_schema_is_dumped_once_with_an_idle_lock_connection, MIG::test_dump_runs_between_ensure_schema_and_run.
- QA-050, QA-051: PM::test_empty_schema_is_not_dumped, MIG::test_no_dump_when_schema_has_no_tables. QA-052: MIG::test_no_dump_without_backup_dir.
- QA-056: PM::test_non_empty_schema_is_dumped_once_with_an_idle_lock_connection.
- QA-060: CLI::test_help_exits_zero, RCLI::test_help_exits_zero, BS::test_entry_points_are_listed.
- QA-071: RC::test_drops_only_own_database, RP::test_restore_check_end_to_end. QA-072: BS::test_defaults.

## partial
- QA-009: the message does not name the variable. QA-011: no test runs two checks and compares the names.
- QA-020: a held lock makes the dump longer than 1 s, but the table is not 200000 rows.
- QA-029: the missing schema is a probe count of 0, with no real-Postgres case.
- QA-032: a fake `QdrantError`, no closed-port run. QA-033: no single test joins a real 401 with the kept dump.
- QA-039: no disk-full test. QA-041: the second run is refused (lock), the case expects both to finish.
- QA-046, QA-047: prune test lacks the archive item and the pre-migration keep of 3 (the review fix adds archive pruning).
- QA-053: downgrade dump uses a fake connection. QA-054: does not read `alembic_version`. QA-055: the connecting role name is not read from the server.
- QA-069: the restore is `pg_restore -f -` into `psql` with `ON_ERROR_STOP` and `--single-transaction`, not `--exit-on-error`. This is a deliberate change (the `transaction_timeout` finding). The case text is out of date.
- QA-070: a fake runner, no real corrupt file.

## not-automated
- QA-057: needs two concurrent `migrate` processes. QA-058: no test runs `ota-backup` twice. QA-059: the gate without Docker was run by hand (1158 passed).
- QA-061: needs an image build (done by hand: trixie, client 17.12, +59 MB). QA-062, QA-064, QA-065: no test of the rendered compose config. QA-063: needs a running compose stack.
- QA-066: no test lists the databases of a fresh `postgres-test` (the integration fixtures use the marker). QA-067: no test checks the guide text. QA-068: the RTO has no stated data size.

## fail
None.
