# QA results: firmware checks in CI (issue #105)

Run on PR #107, head 94a9f1d, firmware workflow run 48619059169.

| Check | Status | Evidence |
|---|---|---|
| YAML has jobs `host-tests` and `build`, and the expected paths | pass | `done_when` one-liner with `uv run --project server --locked python`. |
| README line `CI runs` under `## Host tests` | pass | `grep -n 'CI runs' firmware/README.md`, line 19. |
| `host-tests` passes on main code | pass | 7 s on GitHub. |
| `build` passes in `espressif/idf:v5.5.2` | pass | 2 min 26 s on GitHub, under the 20-minute budget. Every step succeeded: Fetch components, Build, Tree is clean. |
| A broken host test fails the job | pass | Local: a broken assertion in `test_proto.c` gives `make` exit code 2 (temporary worktree, removed). |
| A changed tracked file fails "Tree is clean" | pass | Local: an edited `dependencies.lock` makes `git status --porcelain --untracked-files=no` print a line. |
| Untracked build output passes "Tree is clean" | pass | Local: a file in `firmware/build/` prints nothing. |
| Server-only PR shows no firmware checks | not-automated | Needs a PR that touches only `server/`. GitHub `paths` filters decide this. Check on the next server-only PR. |
| Server checks still run | pass | `check` 2 min 21 s and `integration` 1 min 28 s on this PR. |

Counts: pass 8, fail 0, not-automated 1.
