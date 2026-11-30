# QA results: retention-job (issue #37)

Basis: the main session ran the whole suite on a throw-away Postgres 16 container (1206 passed, 1 skipped, coverage 97.08%). `ruff`, `ruff format` and `mypy` are clean. The test-engineer mapped each case to the tests by reading them (no run). Seven tests were added afterwards for the cheap gaps and ran green.

Counts (44 cases): pass 33, partial 6, fail 0, not-automated 5.

## Pass
QA-001, 002, 003, 004, 005, 006, 007, 008, 009, 010, 011, 012, 013, 015, 018, 019, 021, 022, 024, 025, 026, 027, 028, 029, 030, 031, 032, 033, 035, 040, 041, 042, 044.
- QA-004, 005, 006: covered by the gate and CI.
- QA-025: 500 conversations x 200 turns deleted in 0.16 s under `statement_timeout=10s`.
- QA-041, 042: confirmed by reading `docs/data-model.md` and `docs/guides/db-setup.md`.

## Partial
- QA-014: Postgres test locks the row with `FOR UPDATE`. No real concurrent turn insert.
- QA-016: only a first-batch non-timeout failure is tested. No failure on the third batch that keeps the first 1000.
- QA-017: no test resumes after a failure.
- QA-020: a fake connect failure and loop survival are tested. No stopped Postgres.
- QA-034: the log is checked for one line with the status and the count. No seeded secret text.
- QA-043: first run after 60 s and a large backlog are tested separately.

## Not automated
- QA-023: no test of `migrate` while the retention lock is held (the keys differ by design).
- QA-036: no test that other tables stay untouched (the SQL only names `conversation`).
- QA-037, 038, 039: the `retention_days` bounds are CHECK constraints from migration 0001. They are covered by the #32 suite, not by new tests.

## Fail
None.
