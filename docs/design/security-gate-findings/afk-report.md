# AFK delivery report: security gate findings

- Start: 2026-12-11 (plan setup), end: 2026-12-11T21:33:25+01:00
- Result: merged. PR 112, squash SHA c6667cd99f4048fb7b0bd03f19b0a7c4255ce7ab. Issue 94 closed, board `done`.

## Phases
- Plan: requirements, brief, decision, one task (S), spec. Artifact checks OK.
- Build: one line changed in `server/src/ota_server/db/setup.py` (`# nosec B101` with a reason comment).
- Verify: QA 4 of 4 pass (`qa/results.md`). CI: `check` and `integration` passed in 1 round. No review threads.

## Reviews
| Gate | Reviewer | Effort | Verdict |
|---|---|---|---|
| G1 | solution-architect (opus) | low | PASS. Nit fixed: caller name `setup_instance()`. |
| G2 | code-reviewer | low | PASS WITH WARNINGS. The reviewer had no shell, so its gate layers did not run. I ran the project gate myself: ruff, format, mypy, pytest pass. |

## Decisions
- B101 at `setup.py`: false positive. `setup_instance()` raises on a missing URL before it calls `_connect`. Chose `nosec` over a second `SetupError` (duplicate check in a `pragma: no cover` function) and over a signature change (scope growth).
- `retention.py`: no finding. SQL uses constants and bind parameters.
- The nosec marker sits on line 48 and its reason on line 47. Bandit accepts it, and a reason after the ID would give a "not a test name" warning.

## Deviation
- The generic quality gate (security, structure) still fails on items outside the two files. They exist on main. The project gate does not run bandit or pylint.
- git-agent opened the PR as draft, then marked it ready.

## Follow-ups
| Issue | Board | Reason |
|---|---|---|
| [113](https://github.com/Stihotvor/open-thought-ai/issues/113) | done | B101 in migration 0005, B105 in `web/page_auth.py`, 548-line test module. The owner chose to add bandit and pylint to `gate.sh` and CI. Merged in PR 115 (c5f85a2). |
