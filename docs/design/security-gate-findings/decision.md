# Decision: security gate findings (issue #94)

## Overview
Examine the two bandit findings areas in `db/retention.py` and `db/setup.py`. Fix real risks. Suppress false positives with a reason.

## Goals and Non-Goals
Goals: the gate reports no unexplained security finding in both files. Each verdict is recorded here.
Non-Goals: other files, bandit config, `Connect` signature change.

## Verdicts
| File:line | Rule | Verdict | Reason |
|---|---|---|---|
| `db/setup.py:47` | B101 | false positive | The assert only narrows `admin_database_url` for mypy. `setup_instance()` raises at line 295 when the URL is None, before `_connect` runs. With `python -O` the code still fails closed with `AttributeError`. |
| `db/retention.py` | none | no finding | f-string SQL uses module constants only (`AGE`, `OLD`). User input goes through bind parameters (`:cutoff`, `:d`). |

## Technical Plan
Add `# nosec B101 - ...` to `setup.py:47`. No logic change. One task.

## Alternatives Considered
See `brief.md`: raise `SetupError` (adds a duplicate check and an uncovered branch) and change the `Connect` signature (scope growth). Both rejected. Choice gives up: a runtime check inside `_connect`, which stays safe because the caller check exists.

## Detailed Implementation
- `server/src/ota_server/db/setup.py`: add the `nosec` comment with the reason on the assert line. Keep the `pragma: no cover` text. The line stays under 100 characters.
