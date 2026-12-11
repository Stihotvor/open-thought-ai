# QA results: security gate findings (issue #94)

Runner: bandit 1.9.4, ruff, mypy and pytest from `server/.venv`.

| Case | Status | Evidence |
|---|---|---|
| QA-001 | PASS | bandit on both files: 0 issues (Low 0, Medium 0, High 0), 1 issue skipped by a specific nosec. |
| QA-002 | PASS | No "Test in comment" warning for the new comment. |
| QA-003 | PASS | `ruff format --check`: 208 files formatted. `mypy src tests`: no issues. Gate `lint`, `types`, `tests` checks: PASS. |
| QA-004 | PASS | `git diff --numstat`: setup.py 2 added, 1 removed. No other file in server/. |

Whole-tree gate note (not in scope): the generic quality gate `security` check still fails on B101 in migration 0005 and B105 in `web/page_auth.py:36`. Its `structure` check fails on `tests/integration/test_audit_retention_pg.py` (548 of 500 lines). All three exist on origin/main and are outside the two files of this issue. The project gate `scripts/gate.sh` does not run bandit or pylint.
