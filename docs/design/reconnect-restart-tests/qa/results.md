# QA results: reconnect and server restart (issue 39)

10 sequential runs of `server/tests/test_reconnect.py` and `server/tests/test_server_restart.py` (`server/.venv/bin/pytest -p no:cacheprovider --no-cov`, 30 s limit per run): 10 passed, 0 failed, 5 tests per run, pytest time 3.68 to 5.11 s.

Totals: 6 pass, 1 partial, 0 fail, 1 not-automated. No test or product file was changed.

| Case | Status | Why (citing the test) |
|---|---|---|
| QA-001 | pass | `server/tests/test_reconnect.py:137` `test_reconnect_carries_no_audio_and_no_history`: after a dropped unfinished turn, the source gets exactly the new audio and an empty history (line 166), and the dropped turn never reaches it (line 165). It uses other byte values and lengths than the case. |
| QA-002 | pass | `server/tests/test_reconnect.py:87` `test_lost_connection_mid_reply_closes_the_source[disconnect]`: the source closes within 2 s (line 93), then a new connection ends a turn with `done` (line 99). |
| QA-003 | partial | `server/tests/test_reconnect.py:87` `...[replacement]`: close code 4000 (line 82) and source closed within 2 s are asserted. The case's "a turn on connection 2 returns no 0x11 byte" is not: the turn runs on a third connection (line 96) and the reply bytes are discarded (line 98). `test_reconnect_carries_no_audio_and_no_history` covers isolation after a disconnect, not after a replacement. |
| QA-004 | pass | `server/tests/test_reconnect.py:102` `test_end_of_the_old_session_keeps_the_new_one_in_the_slot`: after the old session has ended, a third connection closes the second with 4000 (line 123). |
| QA-005 | pass | `server/tests/test_server_restart.py:114` `test_sigterm_mid_reply_then_restart_on_the_same_port`: close code 1012, no `reply.end`, exit within 5 s (G1 limit), no `Traceback` on stderr (lines 130-134). The 5 s wait at line 131 starts after the close frame arrives, not at SIGTERM; the whole test, both server starts included, took 3.27 s in the timed run. |
| QA-006 | pass | Same test, lines 136-140: a new process takes the same port and an echo turn ends with turn id 1 and `done`. |
| QA-007 | not-automated | No existing test found that sends a wrong token while a session is live. `server/tests/test_gateway.py:150` `test_bad_token_closes_4401` and `server/tests/test_token_holder.py:86` `test_old_token_rejected_after_set` check refusal only, with no live session. Beyond the issue. Searched by test name (`token`, `replac`, `auth`, `4401`) and read those two files. |
| QA-008 | pass | 10 of 10 runs passed, each well under 30 s; no database or Docker used. Waits in the tests are bounded (`bounded`, `WAIT_S`); the `client` fixture's app startup and teardown have no deadline of their own. |
