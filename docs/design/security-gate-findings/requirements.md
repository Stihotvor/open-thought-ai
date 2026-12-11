# Requirements: security gate findings in db/retention.py and db/setup.py (issue #94)

Context (fact): the quality gate security check is `bandit -q -r . -x ./.venv,./venv,./tests`, run in `server/`. Issue #37 did not examine its findings for the two files.

Current result for the two files (fact, run on origin/main 82da451):
- `server/src/ota_server/db/retention.py`: no finding.
- `server/src/ota_server/db/setup.py:47`: B101 (assert used), severity Low, confidence High. The line is `assert settings.admin_database_url is not None` in `_connect`.

## Business Goals
- The gate reports no unexplained security finding in both files.
- Each finding gets a written verdict: real risk or false positive, with the reason.

## Technical Constraints
- Python, bandit 1.9.4 from the project dev group. Do not add a dependency.
- Do not change the gate command or the bandit config.
- A suppression uses the repo style: `# nosec <ID> - <reason>` on the flagged line (see `db/check.py:47`).
- Scope: the two files only. Findings elsewhere (B101 in migration 0005, B105 in `web/page_auth.py:36`) stay out of this issue.

## Edge Cases
- `retention.py` builds SQL from module constants (`AGE`, `OLD`) in f-strings. Bandit does not flag it. The verdict still goes in the record, so a later reader knows it was examined.
- `_connect` is a test hook default (`Connect` type) and is marked `pragma: no cover`. A change must not add uncovered lines that lower coverage under `fail_under = 90`.

## Failure Modes
- If the assert is removed with no replacement, mypy strict fails on `get_secret_value()` of an optional value.
- If a `nosec` has no reason, the next reader cannot tell a real risk from a silenced one.

## Success Metrics
- `bandit -q -r src/ota_server/db/retention.py src/ota_server/db/setup.py -c pyproject.toml` reports zero issues.
- The full gate (`ruff`, `mypy --strict`, bandit, pylint, pytest) stays green.
- Verdict for each finding is recorded in `decision.md`.
