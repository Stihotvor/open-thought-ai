# QA results: admin login (issue #36)

Basis: unit/http run of `server/tests/test_web_auth_*.py`, `test_web_admin_hash_cli.py` and the new `server/tests/test_web_auth_qa_gaps.py` with `server/.venv/bin/pytest -p no:cacheprovider --no-cov`: 26 passed in the files re-run after the gap work (qa_gaps, throttle, hash cli), 1 integration skipped (no `OTA_TEST_DATABASE_URL`). The cases that already had a test were mapped to tests by test name (case ids are in docstrings for the 13 gap cases only), so the mapping of the other cases is by name, not re-checked line by line. Integration cases QA-139, 140, 141 ran on a throw-away postgres:16 container (compose project `open-thought-ai-admin-login`): pass. Final gate run by the lead (see below).

Counts (56 cases): pass 53, partial 2 (QA-147, 152), fail 0, not-automated 1 (QA-155).

## Table
| Case | Status | Test |
|---|---|---|
| QA-100 | pass | test_web_auth_pages::test_login_ok |
| QA-101 | pass | test_web_auth_pages::test_wrong_password |
| QA-102 | pass | test_web_auth_pages::test_same_message_and_time |
| QA-103 | pass | test_web_auth_pages::test_missing_password_field |
| QA-104 | pass | test_web_auth_throttle::test_ip_lock_on_fifth_failure, test_web_auth_pages::test_lockout_blocks_the_correct_password |
| QA-105 | pass | test_web_auth_pages::test_four_failures_do_not_lock_and_success_clears |
| QA-106 | pass | test_web_auth_throttle::test_failures_outside_window_do_not_count |
| QA-107 | pass | test_web_auth_pages::test_lock_ends_after_15_minutes |
| QA-108 | pass | test_web_auth_throttle::test_global_lock_across_ips |
| QA-109 | pass | test_web_auth_pages::test_lockout_blocks_the_correct_password |
| QA-110 | pass | test_web_auth_review_fixes::test_correct_password_after_limit_never_logs_in_concurrently, test_web_auth_password::test_wrong_password_performs_one_verify |
| QA-111 | pass | test_web_auth_throttle::test_success_clears_ip, test_web_auth_pages::test_four_failures_do_not_lock_and_success_clears |
| QA-112 | pass | test_web_auth_throttle::test_table_cap_drops_oldest |
| QA-113 | pass | test_web_auth_pages::test_missing_and_wrong_csrf_on_session_route |
| QA-114 | pass | test_web_auth_pages::test_missing_and_wrong_csrf_on_session_route |
| QA-115 | pass | test_web_auth_pages::test_forged_origin_and_referer |
| QA-116 | pass | test_web_auth_pages::test_forged_origin_and_referer |
| QA-117 | pass | test_web_auth_pages::test_login_double_submit |
| QA-118 | pass | test_web_auth_pages::test_login_double_submit |
| QA-119 | pass | test_web_auth_pages::test_login_double_submit |
| QA-120 | pass | test_web_auth_pages::test_session_cookie_flags[False], [True] |
| QA-121 | pass | test_web_auth_qa_gaps::test_qa_121_session_ids_are_unique_and_long |
| QA-122 | pass | test_web_auth_pages::test_idle_expiry, test_web_auth_sessions::test_idle_expiry_and_touch |
| QA-123 | pass | test_web_auth_pages::test_absolute_expiry |
| QA-124 | pass | test_web_auth_pages::test_unknown_cookie |
| QA-125 | pass | test_web_auth_pages::test_new_id_on_login |
| QA-126 | pass | test_web_auth_pages::test_logout_and_repeat |
| QA-127 | pass | test_web_auth_pages::test_logout_and_repeat |
| QA-128 | pass | test_web_auth_reauth::test_reauth_window |
| QA-129 | pass | test_web_auth_reauth::test_reauth_window |
| QA-130 | pass | test_web_auth_reauth::test_reauth_rotates_and_audits |
| QA-131 | pass | test_web_auth_reauth::test_reauth_wrong_password_counts_toward_throttle |
| QA-132 | pass | test_web_auth_reauth::test_open_redirect_is_refused (3 params) |
| QA-133 | pass | test_web_auth_reauth::test_allowlisted_next_is_honored |
| QA-134 | pass | test_web_auth_pages::test_other_peer_gets_404 |
| QA-135 | pass | test_web_auth_pages::test_guard_before_session_and_every_page, test_web_auth_wiring::test_guard_runs_before_session |
| QA-136 | pass | test_web_auth_wiring::test_every_web_route_is_guarded_and_needs_a_session |
| QA-137 | pass | test_web_auth_pages::test_guard_before_session_and_every_page |
| QA-138 | pass | test_web_auth_pages::test_static_needs_only_the_allowlist |
| QA-139 | pass | tests/integration/test_web_auth_pg.py::test_qa_139_six_audit_rows; ran on a throw-away postgres:16 container |
| QA-140 | pass | tests/integration/test_migration_0003.py::test_app_role_can_insert_and_select_only; ran on a throw-away postgres:16 container |
| QA-141 | pass | tests/integration/test_migration_0003.py::test_check_constraint_rejects_unknown_event; ran on a throw-away postgres:16 container |
| QA-142 | pass | test_web_auth_pages::test_database_down_login_still_works |
| QA-143 | pass | test_web_auth_qa_gaps::test_qa_143_db_error_logs_class_only (also test_web_auth_audit::test_open_error_is_logged_by_class_name_only) |
| QA-144 | pass | test_web_auth_wiring::test_startup_without_hash |
| QA-145 | pass | test_web_auth_wiring::test_startup_with_bad_hash_does_not_echo |
| QA-146 | pass | test_web_auth_wiring::test_web_off_needs_no_hash |
| QA-147 | partial | test_web_admin_hash_cli::test_prints_only_the_hash (one $argon2id$ line, verifies, no echo into stdout/stderr). The real hidden terminal prompt stays manual |
| QA-148 | pass | test_web_admin_hash_cli::test_no_password_argument |
| QA-149 | pass | test_web_auth_wiring::test_no_secret_in_logs_pages_or_audit |
| QA-150 | pass | test_web_auth_pages::test_forwarded_for_is_ignored |
| QA-151 | pass | test_web_auth_pages::test_csp_form_action |
| QA-152 | partial | test_web_auth_qa_gaps::test_qa_152_restart_ends_sessions_and_lockouts (a new auth state holds no session and no lock). A real process restart is manual |
| QA-153 | pass | test_web_auth_qa_gaps::test_qa_153_session_store_capped_and_swept |
| QA-154 | pass | test_web_auth_wiring::test_verify_is_bounded_to_two (the 500 ms /healthz part not checked by name) |
| QA-155 | not-automated | Needs a real database stopped during a live device WebSocket session; not cheap in a unit run. Related: test_web_auth_pages::test_database_down_login_still_works |

## Fail
None.

## Next step
The lead runs `server/tests/integration/test_web_auth_pg.py` and `test_migration_0003.py` with the Postgres env: QA-139, 140, 141 move to pass if green. QA-155 and the manual halves of QA-147 and QA-152 need a manual run.

## Gate (2026-12-02)
`ruff check`, `ruff format --check` and `mypy src tests` are clean. Full pytest with the Postgres container: 1449 passed, 1 skipped, coverage 97.3% (floor 90%). Security pass: PASS WITH WARNINGS, the one high finding (throttle race) is fixed with tests.
