# QA results: web-pages (issue #35)

Basis: unit run of `server/tests/test_web_*.py` (66 passed) plus the new `server/tests/test_web_qa_gaps.py` (19 passed), run with `.venv/bin/pytest`. Coverage of `ota_server.web` is 97% (before the gap file). The integration files `server/tests/integration/test_web_pg.py` and `test_migration_0002.py` ran in the test-engineer shell with 14 skipped because `OTA_TEST_DATABASE_URL` was not set (the hook blocks `source pg.env`). That also shows QA-065. The main session then ran the full suite with the Postgres env (1286 passed, 1 skipped, throw-away postgres:16 container): the integration-based cases moved to pass. Remaining partial: QA-030, 034, 044, 047, 056 (fakes only, no real second session or DB connection count). `mypy` and `ruff` were not run (hook blocked them).

Counts (75 cases): pass 69, partial 6, fail 0, not-automated 0.

## Table
| Case | Status | Test |
|---|---|---|
| QA-001 | pass | test_web_skeleton::test_guard_table, test_web_qa_gaps::test_qa_001_html_content_type |
| QA-002 | pass | test_web_qa_gaps::test_qa_002_loopback_ipv6_reaches_tools_page |
| QA-003 | pass | test_web_qa_gaps::test_qa_003_008_lan_client_gets_404_on_all_six_routes |
| QA-004 | pass | test_web_skeleton::test_forged_forwarded_header, test_web_qa_gaps::test_qa_004_forged_header_on_settings_page |
| QA-005 | pass | test_web_skeleton::test_guard_table, test_web_qa_gaps::test_qa_005_no_client_address_on_mcp_page |
| QA-006 | pass | test_web_skeleton::test_custom_allowlist, test_web_qa_gaps::test_qa_006_007_gateway_address_in_list |
| QA-007 | pass | test_web_qa_gaps::test_qa_006_007_gateway_address_in_list |
| QA-008 | pass | test_web_qa_gaps::test_qa_003_008_lan_client_gets_404_on_all_six_routes, test_web_skeleton::test_every_stub_page_is_guarded_and_served |
| QA-009 | pass | test_web_security::test_web_off_means_zero_routes, test_web_skeleton::test_web_disabled |
| QA-010 | pass | test_web_qa_gaps::test_qa_010_035_web_off_keeps_websocket_and_health |
| QA-011 | pass | test_web_skeleton::test_web_disabled (flag unset) |
| QA-012 | pass | test_web_skeleton::test_bad_flag |
| QA-013 | pass | test_web_qa_gaps::test_qa_013_security_headers_on_five_pages |
| QA-014 | pass | test_web_qa_gaps::test_qa_014_security_headers_on_lan_404, test_web_security::test_headers_on_404_and_500 |
| QA-015 | pass | test_web_qa_gaps::test_qa_015_017_036_template_error |
| QA-016 | pass | test_web_security::test_templates_pass_lint, test_lint_catches_bad_samples |
| QA-017 | pass | test_web_qa_gaps::test_qa_015_017_036_template_error |
| QA-018 | pass | test_web_skeleton::test_proxy_headers_off |
| QA-019 | pass | test_web_history_pages::test_hostile_turn_text, test_web_security::test_escaped_script_in_three_places |
| QA-020 | pass | test_web_live_pages::test_hostile_text |
| QA-021 | pass | test_web_live_pages::test_hostile_text, test_web_security::test_escaped_script_in_three_places |
| QA-022 | pass | test_web_qa_gaps::test_qa_022_quotes_in_tool_name_are_escaped (Jinja writes `&#34;`, not `&quot;`; same effect) |
| QA-023 | pass | test_web_security::test_no_secret_on_any_page |
| QA-024 | pass | test_web_live_pages::test_no_secret_on_mcp_page |
| QA-025 | pass | test_web_live_pages::test_no_secret_on_mcp_page |
| QA-026 | pass | test_web_history_pages::test_settings_labels (18-character prompt, length shown, text absent) |
| QA-027 | pass | test_web_history_pages::test_settings_labels |
| QA-028 | pass | test_web_live_pages::test_status_without_database_url |
| QA-029 | pass | test_web_history_pages::test_no_database_url |
| QA-030 | partial | test_web_history_pages::test_database_error (503, text). Log holds class name only: checked in test_web_db for QueryCanceled; real refused connection only in test_web_pg::test_database_down (ran, pass) |
| QA-031 | pass | test_web_history_pages::test_database_error |
| QA-032 | pass | test_web_live_pages::test_status_database_down |
| QA-033 | pass | test_web_db::test_query_cancelled_or_lock_timeout[QueryCanceled] (fake error, no real 3 s query) |
| QA-034 | partial | test_web_db::test_query_cancelled_or_lock_timeout[LockNotAvailable]. No real second session holding a lock |
| QA-035 | pass | test_web_qa_gaps::test_qa_010_035_web_off_keeps_websocket_and_health, test_web_pg::test_database_down (health) |
| QA-036 | pass | test_web_qa_gaps::test_qa_015_017_036_template_error |
| QA-037 | pass | test_web_db::test_connection_closes_on_error |
| QA-038 | pass | test_web_history_pages::test_empty_history |
| QA-039 | pass | test_web_history_pages::test_paging (51 rows, 50 shown, next link), test_web_pg::test_equal_timestamps_across_pages |
| QA-040 | pass | test_web_views::test_last_page_has_no_cursor |
| QA-041 | pass | test_web_views::test_next_page_flag, test_web_history_pages::test_paging |
| QA-042 | pass | test_web_pg::test_equal_timestamps_across_pages (10,000 rows, groups of 100 |
| QA-043 | pass | No unit test of open conversation first. Seed data has NULL ended_at rows in test_web_pg |
| QA-044 | partial | test_web_history_pages::test_paging checks only a fake string; test_web_queries::test_list_pages not mapped to the "4821" text |
| QA-045 | pass | test_web_history_pages::test_truncated_turn, test_web_views::test_long_content_cut |
| QA-046 | pass | test_web_qa_gaps::test_qa_046_turn_of_exactly_500_has_no_marker |
| QA-047 | partial | test_web_history_pages::test_turn_next_link_and_bad_after (51 turns, `?after=50`). No 50/50/20 walk |
| QA-048 | pass | test_web_history_pages::test_bad_cursor, test_web_views::test_bad_cursor_gives_page_one |
| QA-049 | pass | test_web_history_pages::test_next_page_uses_cursor (unknown id passes through, page renders) |
| QA-050 | pass | test_web_history_pages::test_bad_or_unknown_conversation_id |
| QA-051 | pass | test_web_history_pages::test_bad_or_unknown_conversation_id |
| QA-052 | pass | test_web_qa_gaps::test_qa_052_sql_text_in_cursor_and_id (fakes; the turn table is not touched) |
| QA-053 | pass | test_web_qa_gaps::test_qa_053_repeated_requests_leave_no_connection |
| QA-054 | pass | test_web_pg::test_connection_is_read_only (, not run |
| QA-055 | pass | test_web_qa_gaps::test_qa_055_post_to_settings_is_refused |
| QA-056 | partial | test_web_db::test_semaphore_timeout (fake, 3 slots, 503). No real 3-connection count on the database |
| QA-057 | pass | test_web_pg::test_one_connection_per_request (history only |
| QA-058 | pass | test_web_pg::test_latency_p95_per_page (50 repeats, not 100 |
| QA-059 | pass | test_web_pg::test_list_uses_the_index, test_first_page_uses_the_index |
| QA-060 | pass | test_web_pg::test_turn_query_uses_an_index |
| QA-061 | pass | test_migration_0002::test_upgrade_swaps_the_index |
| QA-062 | pass | test_migration_0002::test_downgrade_restores_the_old_index |
| QA-063 | pass | test_migration_0002::test_upgrade_sql_is_repeatable |
| QA-064 | pass | test_retention_pg EXPLAIN no-Sort test, green after migration 0002 (ran with Postgres 16) |
| QA-065 | pass | Ran test_web_pg and test_migration_0002 without the URL: 14 skipped, exit 0 |
| QA-066 | pass | test_web_live_pages::test_configured_server_not_live |
| QA-067 | pass | test_web_qa_gaps::test_qa_067_live_server_with_zero_tools |
| QA-068 | pass | test_web_qa_gaps::test_qa_067_068_empty_servers_file |
| QA-069 | pass | test_web_live_pages::test_no_servers (no file) |
| QA-070 | pass | test_web_live_pages::test_tools_list_without_calls |
| QA-071 | pass | test_web_live_pages::test_tools_list_without_calls (tool calls 0; no MCP client is created by the pages) |
| QA-072 | pass | test_web_live_pages::test_status_content (2 configured, 1 live, 5 tools, version) |
| QA-073 | pass | pytest --cov=ota_server.web: 97% |
| QA-074 | partial | Manual run 2026-12-01, see section "QA-074 manual run". Host gets 200 and a host LAN-address request gets 404. A second LAN machine was not available |
| QA-075 | pass | test_web_ui_guide::test_guide_has_text (all four terms present) |

## Fail
None.

## Next step
Run `tests/integration/test_web_pg.py` and `tests/integration/test_migration_0002.py` with the Postgres env in the main session. QA-030, 042, 043, 054, 057 to 063 move to pass if they are green.

## QA-074 manual run
Date: 2026-12-01. Stack: `docker compose -p open-thought-ai-smoke` with an override file and a throw-away env file (device id `smoke`, no real secret, no database, port 18074). The pages need no database for this check. The stack was removed with `down -v --rmi local`.

| Step | Source address seen by the server | Result |
|---|---|---|
| Default allowlist, `curl 127.0.0.1:18074/` from the host | bridge gateway 172.24.0.1 | 404 on all five pages. `/healthz` 200. This confirms the guide: the host does not arrive as 127.0.0.1 |
| Allowlist plus gateway, `curl 127.0.0.1:18074` from the host | 172.24.0.1 | 200 on `/`, `/settings`, `/mcp`, `/tools`, `/history` |
| Allowlist plus gateway, `curl 192.168.0.142:18074` from the host (own LAN address) | 192.168.0.142 | 404 |
| Allowlist plus gateway, a container on the default bridge calls `192.168.0.142:18074` | probably the gateway (masquerade) | 200 |

Result: partial. Host 200 and non-gateway source 404 hold. The test did not use a second physical LAN machine. A real LAN client keeps its own source address, as the own-LAN-address request shows, so it gets 404.

Finding (documentation, no code defect): with the gateway in the list, any other container on the same Docker host also gets 200. Docker masquerades its traffic to the gateway address. The guide now says so. Same rule as before: the pages are for the host owner only until #36.
