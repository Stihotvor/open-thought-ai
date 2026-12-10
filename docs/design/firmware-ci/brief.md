# Brief: firmware checks in CI (issue #105)

Size: S. One new workflow file and one docs line.

## Overview
Add `.github/workflows/firmware.yml` with 2 jobs: host tests, and the ESP-IDF build in the `espressif/idf:v5.5.2` container. It runs only when a PR touches `firmware/`.

## Analysis
- `server.yml` runs on every PR to main and has 2 jobs. It has no `paths` filter.
- `firmware/test/Makefile` needs only `cc` and `make`, which `ubuntu-latest` has.
- `firmware/dependencies.lock` pins IDF 5.5.2. A local build with the `v5.5` image changed that file.
- Branch protection: unknown. If the firmware checks become required, a `paths` filter would block server-only PRs. Self-answered: do not make them required in this issue.

## Goals vs. Non-Goals
Goals: host tests and the firmware build run on firmware PRs, and fail on a broken change.
Non-Goals: flash or device tests, a cache for managed components, required status checks, changes to `server.yml`.

## Alternatives Weighed
1. **A separate `firmware.yml` with a `paths` filter (recommended).** Mechanism: its own trigger and 2 jobs. Trade-off: one more file. Fails when firmware checks become required checks: skipped runs then block server-only PRs (a later change can add a no-op job).
2. **New jobs in `server.yml`.** Mechanism: 2 more jobs in the same file, with a path check inside each job. Trade-off: one file, but a step-level path check is more code, and the file name no longer fits. Fails when the server workflow changes its trigger: firmware checks change with it.
3. **The `espressif/esp-idf-ci-action` action in place of the container.** Mechanism: a ready action that runs `idf.py build`. Trade-off: less YAML, but a third-party action pinned by tag, and it hides the exact command. Fails when the action changes its inputs.

## Key Decisions
- Pick alternative 1, with the container run as the job `container:`.
- Check that the build leaves the tree clean.
- Document the checks in `firmware/README.md`.

## Review notes
Goldfish pass (egm-design, egm-zoom-out, egm-codebase-details): 0 Blockers, 6 Majors. Fixed in `decision.md`: separate generator test step, `safe.directory`, a clean-tree check on tracked files only, the trigger and security rules, and a time budget with a separate `reconfigure` step. Contested: an explicit `idf.py set-target`. The committed `firmware/sdkconfig.defaults:1` sets `CONFIG_IDF_TARGET="esp32c3"`, so the default target is already esp32c3.
Auto-review round 1 (decision, tasks, spec): 0 Blockers, 5 Majors, all fixed: a checkout step in host-tests, the build time check is now the 20-minute timeout, lockfile drift is a known intended failure, a Verification section, and the README line goes under `## Host tests`.
