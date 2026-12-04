# QA results: settings-db (issue #92)

Run: `server/.venv/bin/pytest -q server/tests` -> 1359 passed, 133 skipped, 1 failed (QA-016).
Postgres integration not run: docker not started on request (earlier attempt hit ".env permission denied").
New tests: /home/yevhend/claude-projects/open-thought-ai/server/tests/test_qa_settings_db.py, /home/yevhend/claude-projects/open-thought-ai/server/tests/test_qa_settings_db_more.py (fake engine, no Postgres).
Existing tests in /home/yevhend/claude-projects/open-thought-ai/server/tests/ are cited as file::test.

| Case | Status | Evidence |
|---|---|---|
| QA-001 | pass | test_qa_settings_db_more.py::test_qa_001_row_reaches_the_hello_frame (fake engine -> lifespan -> hello); test_gateway.py::test_hello_and_session_use_the_snapshot |
| QA-002 | pass | test_qa_settings_db_more.py::test_qa_002_row_reaches_the_pipeline (TTS body voice "x", chat prompt Polish) |
| QA-003 | pass | test_qa_settings_db_more.py::test_qa_003_confirm_texts_use_the_row_language (session built with row language, hub holds it, pl text differs from en) |
| QA-004 | pass | test_lifespan_voice_settings.py::test_no_database_url_gives_defaults; test_voice_settings.py::test_defaults_match_the_migration |
| QA-005 | pass | test_qa_settings_db_more.py::test_qa_005_default_volume_is_50 |
| QA-006 | pass | test_qa_settings_db_more.py::test_qa_006_old_env_vars_are_ignored_with_a_row; test_config.py::test_voice_fields_are_gone |
| QA-007 | pass | test_qa_settings_db_more.py::test_qa_007_old_env_vars_are_ignored_without_database |
| QA-008 | pass | test_qa_settings_db_more.py::test_qa_008_row_change_needs_a_restart (row edited after first connect, 2nd hello 30, 1 query) |
| QA-009 | pass (fake engine) | test_qa_settings_db_more.py::test_qa_009_and_033_restart_applies_the_row_and_is_stable; real Postgres not run |
| QA-010 | pass | test_qa_settings_db_more.py::test_qa_010_empty_prompt_leaves_prompt_unchanged |
| QA-011 | pass | test_qa_settings_db_more.py::test_qa_011_non_empty_prompt_is_appended |
| QA-012 | pass | test_qa_settings_db_more.py::test_qa_012_prompt_of_2000_characters_loads |
| QA-013 | pass | test_voice_settings.py::test_prompt_too_long |
| QA-014 | pass | test_voice_settings.py::test_invalid_value (volume=101, same rule as 150) |
| QA-015 | pass | test_voice_settings.py::test_database_error |
| QA-016 | FAIL | test_qa_settings_db_more.py:251 `assert 'settings row is missing' == 'settings row missing'`. Product code: server/src/ota_server/db/voice_settings.py:62 raises "settings row is missing". Wording only; startup does stop. Fix the product message or the case text. |
| QA-017 | pass | test_qa_settings_db_more.py::test_qa_017_database_down_does_not_serve (app start raises, class name only) |
| QA-018 | pass | test_qa_settings_db_more.py::test_qa_018_log_has_no_prompt_text_or_url (one INFO line source=db + updated_at; no prompt, URL, password in any record) |
| QA-019 | pass | test_lifespan_voice_settings.py::test_no_database_url_gives_defaults (source=default) |
| QA-020 | pass | test_gateway.py::test_echo_mode_hello_reads_the_row |
| QA-021 | pass | test_gateway.py::test_hello_without_lifespan_uses_defaults |
| QA-022 | pass | test_web_views.py::test_env_fields_hold_only_pipeline; test_web_history_pages.py::test_settings_labels (rendered page) |
| QA-023 | pass | test_web_history_pages.py::test_settings_labels (">db<" count 7 incl. the five keys); test_web_views.py::test_settings_view_holds_no_secret |
| QA-024 | pass | test_web_history_pages.py::test_settings_labels ("not used yet" count 2: speech_cap_s, memory_retention_days) |
| QA-025 | pass | test_web_history_pages.py::test_settings_labels (prompt text absent, "18 characters"-style length shown); test_web_views.py::test_env_fields_hold_only_pipeline |
| QA-026 | pass | test_web_history_pages.py::test_settings_labels ("Changes apply after a server restart.") |
| QA-027 | pass | test_qa_settings_db_more.py::test_qa_027_settings_page_needs_login |
| QA-028 | pass | test_retention.py (run_retention reads retention_days from the settings row and deletes by it; fake connection) |
| QA-029 | pass | test_qa_settings_db.py::test_qa_029_deploy_files_drop_moved_vars |
| QA-030 | pass | test_qa_settings_db_more.py::test_qa_030_docs_note (a docs guide mentions OTA_VOLUME ignored, restart, 60) |
| QA-031 | pass (partial evidence) | full run passes with no OTA_TEST_DATABASE_URL, 133 skipped; coverage vs fail_under not measured |
| QA-032 | NOT AUTOMATED | integration/test_voice_settings_db.py skipped: Postgres not started (docker off by instruction) |
| QA-033 | pass (fake engine) | test_qa_settings_db_more.py::test_qa_009_and_033_restart_applies_the_row_and_is_stable (3 restarts, only SELECT); real Postgres not run |
| QA-034 | pass (fake engine) | test_qa_settings_db_more.py::test_qa_034_only_selects_are_issued; app-role grant needs Postgres, not run |
| QA-035 | pass | test_qa_settings_db_more.py::test_qa_035_latency_tool_keeps_its_own_voice_env |
| QA-036 | pass | test_qa_settings_db_more.py::test_qa_036_speech_cap_and_memory_retention_are_not_read; test_gateway.py::test_30_s_of_audio_starts_the_reply |

Counts: pass 34 (QA-009, 033, 034 on a fake engine only; QA-031 coverage unmeasured), fail 1 (QA-016), not automated 1 (QA-032), partial 0.
