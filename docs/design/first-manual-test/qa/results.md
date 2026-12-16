# QA results: first manual test

Method: each pytest case id was matched to tests by id tag or by name. The full gate (server/scripts/gate.sh, with integration tests on Postgres 16) passed on the head before the review fixes: 1715 passed, 1 skipped. A `pass` means a test covers the case and the suite passed. The owner runs the `not-automated` cases at the end.

| Case | Status | Evidence |
|---|---|---|
| QA-001 | pass | test_audit_retention_pg.py, test_qa_confirm_hub.py, test_qa_device_tools.py, test_qa_mcp_transports.py, test_qa_settings_db_more.py, test_qa_tool_safety_ssrf.py, test_web_qa_gaps.py |
| QA-002 | pass | test_qa_confirm_hub.py, test_qa_device_tools.py, test_qa_mcp_transports.py, test_qa_settings_db_more.py, test_qa_tool_safety_ssrf.py, test_qa_vad_transcript.py, test_web_qa_gaps.py |
| QA-003 | pass | test_qa_confirm_hub.py, test_qa_device_tools.py, test_qa_mcp_transports.py, test_qa_settings_db_more.py, test_qa_tool_safety_ssrf.py, test_web_qa_gaps.py |
| QA-004 | pass | test_qa_confirm_hub.py, test_qa_device_tools.py, test_qa_mcp_transports.py, test_qa_tool_safety_ssrf.py, test_web_qa_gaps.py |
| QA-005 | pass | test_qa_confirm_hub.py, test_qa_device_tools.py, test_qa_mcp_transports.py, test_qa_settings_db_more.py, test_qa_tool_safety_ssrf.py, test_web_qa_gaps.py |
| QA-006 | pass | test_audit_retention_pg.py, test_qa_alembic_pg.py, test_qa_confirm_hub.py, test_qa_device_tools.py, test_qa_mcp_transports.py, test_qa_settings_db_more.py, test_qa_tool_safety_ssrf.py, test_web_qa_gaps.py |
| QA-007 | pass | test_qa_alembic_pg.py, test_qa_confirm_hub.py, test_qa_device_tools.py, test_qa_mcp_failures.py, test_qa_settings_db_more.py, test_qa_tool_safety_ssrf.py |
| QA-008 | pass | test_qa_device_tools.py, test_qa_mcp_failures.py, test_qa_settings_db_more.py, test_qa_tool_safety_ssrf.py |
| QA-009 | pass | test_qa_alembic_pg.py, test_qa_device_tools.py, test_qa_mcp_transports.py, test_qa_settings_db_more.py, test_qa_tool_safety_ssrf.py, test_retention_pg.py |
| QA-010 | pass | test_audit_retention_pg.py, test_qa_alembic_pg.py, test_qa_confirm_hub.py, test_qa_device_tools.py, test_qa_mcp_transports.py, test_qa_settings_db_more.py, test_qa_tool_safety_ssrf.py, test_web_qa_gaps.py |
| QA-011 | not-automated | manual, owner: live latency run needs the board, models and a person |
| QA-012 | not-automated | manual, owner: live run |
| QA-013 | not-automated | manual, owner: live run |
| QA-014 | not-automated | manual, owner: live run |
| QA-015 | pass | test_audit_retention_pg.py, test_qa_confirm_hub.py, test_qa_device_tools.py, test_qa_mcp_config.py, test_qa_tool_safety_ssrf.py, test_web_qa_gaps.py |
| QA-016 | pass | test_audit_retention_pg.py, test_qa_alembic_pg.py, test_qa_confirm_hub.py, test_qa_mcp_config.py, test_qa_settings_db_more.py, test_qa_tool_safety_ssrf.py |
| QA-017 | pass | test_qa_confirm_hub.py, test_qa_device_tools.py, test_qa_mcp_config.py, test_qa_settings_db_more.py, test_qa_tool_safety_ssrf.py, test_qa_vad_transcript.py |
| QA-018 | pass | test_qa_alembic_pg.py, test_qa_confirm_hub.py, test_qa_device_tools.py, test_qa_mcp_failures.py, test_qa_settings_db_more.py, test_qa_tool_safety_ssrf.py |
| QA-019 | pass | test_qa_alembic_pg.py, test_qa_confirm_hub.py, test_qa_device_tools.py, test_qa_mcp_failures.py, test_qa_tool_safety_ssrf.py |
| QA-020 | pass | test_audit_retention_pg.py, test_qa_alembic_pg.py, test_qa_confirm_hub.py, test_qa_device_tools.py, test_qa_mcp_failures.py, test_qa_tool_safety_net.py, test_qa_vad_transcript.py |
| QA-021 | pass | test_audit_retention_pg.py, test_qa_alembic_pg.py, test_qa_confirm_hub.py, test_qa_device_tools.py, test_qa_mcp_failures.py, test_qa_tool_safety_ssrf.py |
| QA-022 | pass | test_qa_alembic_pg.py, test_qa_confirm_hub.py, test_qa_device_tools.py, test_qa_mcp_failures.py, test_qa_vad_transcript.py, test_retention_pg.py, test_web_qa_gaps.py |
| QA-023 | pass | test_audit_retention_pg.py, test_qa_confirm_hub.py, test_qa_device_tools.py, test_qa_mcp_failures.py, test_qa_tool_safety_ssrf.py, test_qa_vad_transcript.py |
| QA-024 | pass | test_audit_retention_pg.py, test_qa_alembic_pg.py, test_qa_confirm_hub.py, test_qa_mcp_failures.py, test_qa_tool_safety_ssrf.py |
| QA-025 | pass | test_qa_alembic_pg.py, test_qa_confirm_hub.py, test_qa_mcp_failures.py, test_qa_tool_safety_ssrf.py |
| QA-026 | pass | test_qa_alembic_pg.py, test_qa_confirm_hub.py, test_qa_mcp_failures.py, test_qa_vad_transcript.py |
| QA-027 | pass | test_qa_alembic_pg.py, test_qa_confirm_hub.py, test_qa_device_tools.py, test_qa_mcp_failures.py, test_qa_settings_db_more.py, test_qa_tool_safety_config.py, test_retention_pg.py |
| QA-028 | pass | mcp_qa_raw_server.py, test_qa_confirm_hub.py, test_qa_device_tools.py, test_qa_mcp_failures.py, test_qa_tool_safety_net.py, test_qa_vad_transcript.py |
| QA-029 | pass | test_qa_alembic_pg.py, test_qa_confirm_session.py, test_qa_device_tools.py, test_qa_mcp_failures.py, test_qa_settings_db.py, test_qa_vad_transcript.py, test_retention_cli.py |
| QA-030 | pass | test_qa_confirm_session.py, test_qa_device_tools.py, test_qa_mcp_config.py, test_qa_settings_db_more.py, test_qa_tool_safety_net.py, test_qa_vad_transcript.py |
| QA-031 | pass | test_audit_retention_pg.py, test_qa_alembic_pg.py, test_qa_confirm_session.py, test_qa_mcp_config.py |
| QA-032 | pass | test_qa_alembic_pg.py, test_qa_confirm_session.py, test_qa_device_tools_failures.py, test_qa_mcp_config.py, test_qa_tool_safety_net.py, test_qa_vad_transcript.py |
| QA-033 | pass | test_qa_alembic_pg.py, test_qa_confirm_session.py, test_qa_device_tools_failures.py, test_qa_mcp_config.py, test_qa_tool_safety_net.py, test_qa_vad_transcript.py |
| QA-034 | pass | test_qa_alembic_pg.py, test_qa_confirm_session.py, test_qa_device_tools_failures.py, test_qa_mcp_config.py, test_qa_settings_db_more.py |
| QA-035 | pass | test_qa_alembic_pg.py, test_qa_confirm_session.py, test_qa_device_tools_failures.py, test_qa_mcp_config.py, test_qa_settings_db_more.py |
| QA-036 | pass | test_qa_alembic_pg.py, test_qa_confirm_session.py, test_qa_mcp_config.py, test_qa_settings_db_more.py |
| QA-037 | pass | test_qa_alembic_pg.py, test_qa_confirm_session.py, test_qa_device_tools_failures.py, test_qa_mcp_config.py, test_qa_tool_safety_net.py |
| QA-038 | pass | test_qa_alembic_pg.py, test_qa_confirm_hub.py, test_qa_device_tools_failures.py, test_qa_mcp_config.py, test_qa_tool_safety_net.py, test_qa_vad_transcript.py |
| QA-039 | pass | test_qa_alembic_pg.py, test_qa_confirm_hub.py, test_qa_device_tools_failures.py, test_qa_mcp_config.py |
| QA-040 | pass | test_qa_alembic_pg.py, test_qa_confirm_hub.py, test_qa_device_tools_failures.py, test_qa_mcp_transports.py, test_qa_tool_safety_net.py |
| QA-041 | pass | test_qa_alembic_pg.py, test_qa_confirm_session.py, test_qa_device_tools_failures.py, test_qa_mcp_transports.py, test_qa_tool_safety_net.py |
| QA-042 | pass | test_qa_alembic_pg.py, test_qa_confirm_session.py, test_qa_device_tools_failures.py, test_qa_mcp_transports.py, test_qa_tool_safety_config.py |
| QA-043 | pass | test_qa_alembic_pg.py, test_qa_confirm_session.py, test_qa_device_tools_failures.py, test_qa_mcp_transports.py |
| QA-044 | pass | test_qa_alembic_pg.py, test_qa_confirm_session.py, test_qa_device_tools_failures.py, test_qa_mcp_transports.py, test_qa_tool_safety_config.py, test_retention_pg.py |
| QA-045 | pass | test_qa_alembic_pg.py, test_qa_confirm_session.py, test_qa_device_tools_failures.py, test_qa_mcp_transports.py, test_qa_tool_safety_config.py |
| QA-046 | not-automated | manual, owner: live or hardware |
| QA-047 | pass | test_qa_confirm_session.py, test_qa_device_tools_failures.py, test_qa_mcp_transports.py |
| QA-048 | pass | test_qa_device_tools_failures.py, test_qa_mcp_transports.py |
| QA-049 | pass | test_qa_confirm_session.py, test_qa_device_tools_failures.py, test_qa_tool_safety_config.py |
| QA-050 | not-automated | manual, owner: hardware or live |
| QA-051 | not-automated | manual, owner: live run on the local model |
| QA-052 | pass | test_qa_confirm_session.py, test_web_qa_gaps.py |
| QA-053 | pass | test_qa_confirm_session.py, test_web_qa_gaps.py |
| QA-054 | pass | test_qa_confirm_session.py, test_qa_tool_safety_config.py |
| QA-055 | pass | test_qa_confirm_session.py, test_qa_device_tools_failures.py, test_qa_tool_safety_config.py, test_web_qa_gaps.py |
| QA-056 | pass | test_qa_confirm_hub.py, test_qa_confirm_session.py, test_qa_device_tools.py |
| QA-057 | not-automated | manual, owner: flasher needs Chrome or Edge and a board |
| QA-058 | not-automated | manual, owner: hardware |
| QA-059 | pass | firmware/tools/test_make_manifest.py (test_manifest_has_required_fields, test_one_part_at_offset_zero) |
| QA-060 | pass | server/tests/test_headers.py::test_other_pages_keep_strict_csp |
| QA-061 | pass | test_qa_tool_safety_filter.py |
| QA-062 | pass | server/tests/integration/test_migration_0006.py::test_hash_check |
| QA-063 | pass | test_qa_tool_safety_filter.py |
| QA-064 | pass | server/tests/integration/test_migration_0006.py::test_downgrade_refuses_with_new_events |
| QA-065 | pass | test_qa_tool_safety_filter.py |
| QA-066 | pass | server/scripts/gate.sh run on the head before review fixes: exit 0, 1715 passed, 1 skipped, coverage 97 percent, integration on Postgres 16 included |
| QA-067 | not-automated | manual, owner: live |
| QA-068 | not-automated | manual, owner: live reconnect and restart |

Counts: pass 57, partial 0, fail 0, not-automated 11.
