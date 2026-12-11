# Brief: security gate findings (issue #94)

## Overview
Bandit flags one line in the two target files: B101 at `setup.py:47`. This brief decides how to close it.

## Analysis
Facts:
- `setup_instance()` checks `settings.admin_database_url is None` at `setup.py:295` and raises before it calls `connect`. The default `_connect` is the only code that reads the URL, and tests inject their own `connect`.
- The assert in `_connect` only narrows the type for mypy strict. It is not an input check.
- If Python runs with `-O`, the assert disappears. `None.get_secret_value()` then raises `AttributeError`. The process still fails closed, so no auth or data bypass exists.
- `retention.py` has no finding. Its f-string SQL uses only module constants, not input.

Verdict: B101 at `setup.py:47` is a false positive.

## Goals vs. Non-Goals
Goals: zero gate findings in both files, with the reason recorded.
Non-Goals: the other bandit findings in the repo, a bandit config change, a redesign of `Connect`.

## Alternatives Weighed
1. `# nosec B101 - reason` on the line. Mechanism: bandit skips the line. Trade-off: one comment, zero logic change, the narrowing for mypy stays. Fails when: the caller check at line 295 is removed and nobody notices. The `-O` case still fails closed.
2. Replace the assert with `if ... is None: raise SetupError(...)`. Mechanism: explicit runtime check, also narrows the type. Trade-off: repeats the check at line 295, adds an uncovered branch inside a `pragma: no cover` function, adds code. Fails when: the two checks drift apart.
3. Pass the URL as an argument and drop the optional type. Mechanism: change the `Connect` signature `Callable[[SetupSettings], Connection]`. Trade-off: removes the root cause, but changes a test hook used by tests and widens scope. Fails when: other callers of `Connect` exist.

## Key Decisions
- Choose 1. The issue names suppression with a reason as the path for a false positive. It is the smallest change and the failure mode is safe. Option 3 is the strategic fix for the optional type. It is not worth a signature change for one narrowing line, so it is not proposed as follow-up.
