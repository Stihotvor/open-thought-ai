# Decision: firmware checks in CI (issue #105)

Inputs: `requirements.md`, `brief.md`. Size: S.

## Overview
A new workflow `.github/workflows/firmware.yml` runs 2 jobs on PRs that touch the firmware: host tests, and the ESP-IDF build in the pinned `espressif/idf:v5.5.2` container. The build job fails if the build changes a tracked file.

## Goals and Non-Goals
Goals: a broken firmware change fails CI. Server-only PRs do not run the firmware jobs.
Non-Goals: device or flash tests, a component cache, required status checks, changes to `server.yml`.

## Technical Plan
- Trigger: `pull_request` to `main`, `paths: ["firmware/**", ".github/workflows/firmware.yml"]`. Permissions: `contents: read`. No secrets. `actions/checkout@v4`.
- Job `host-tests` (`ubuntu-latest`, `timeout-minutes: 10`):
  1. Checkout (`actions/checkout@v4`).
  2. Step "Firmware host tests": `make -C firmware/test`.
  3. Step "Clip generator test": `python3 firmware/tools/test_gen_sounds.py`.
- Job `build` (`ubuntu-latest`, `container: espressif/idf:v5.5.2`, `timeout-minutes: 20`):
  1. Checkout.
  2. Step "Trust the checkout": `git config --global --add safe.directory "$GITHUB_WORKSPACE"` (the container runs as root).
  3. Step "Fetch components": `idf.py reconfigure` in `firmware/`. A registry outage fails here, not in the build step.
  4. Step "Build": `idf.py build` in `firmware/`.
  5. Step "Tree is clean": `git status --porcelain --untracked-files=no`. If it prints anything, print `git diff` and fail. Build output (`build/`, `managed_components/`, `sdkconfig`) is in `.gitignore` and untracked, so it does not count.
- Shell: the container image sources the IDF environment in its entrypoint, but GitHub runs steps with its own shell. Each IDF step uses `shell: bash` and runs `. "$IDF_PATH/export.sh"` first.
- Docs: `firmware/README.md` gets one line on the CI checks, under the `## Host tests` heading (not inside the numbered build steps).

## Alternatives Considered
From `brief.md`: new jobs in `server.yml` (more code for path checks, wrong file name), and the `esp-idf-ci-action` (a third-party action that hides the command). Reason for the separate file: its own `paths` trigger is the simplest and clearest. It gives up: if the checks become required, skipped runs block server-only PRs. A later change can solve that.

## Detailed Implementation
- `.github/workflows/firmware.yml`: new. The 2 jobs above.
- `firmware/README.md`: one line under the build steps: CI runs the host tests and the build on each PR that touches `firmware/`.

## Risks
- The image is several GB. The first pull can take minutes. The 20-minute budget covers it. The first PR run measures the real time.
- `reconfigure` can rewrite the tracked `firmware/dependencies.lock` when the lock does not match IDF 5.5.2 or the manifest. The clean-tree check then fails on purpose: the lock in the PR is stale and must be committed. The lock pins 5.5.2 today, the same as the image.
- The component registry can be down. The `reconfigure` step makes that failure clear. A rerun fixes it.

## Reconcile
`brief.md` and this file agree. The review notes in `brief.md` list each fix.
