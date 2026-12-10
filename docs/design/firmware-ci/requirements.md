# Requirements: firmware checks in CI (issue #105)

Source: issue #105, `.github/workflows/server.yml`, `firmware/test/Makefile`, `firmware/tools/test_gen_sounds.py`, `firmware/dependencies.lock`, `firmware/README.md`. Size: S.

Each choice comes from the code and the issue. Such answers have the tag `Self-answered`.

## Business Goals
- A PR that breaks the firmware fails in CI before review. Today only a manual local run catches it (#25 found this gap).
- The server CI stays as it is.

## Technical Constraints
1. GitHub Actions on `ubuntu-latest`, like `server.yml`. Permissions: `contents: read` only.
2. Host tests: `make -C firmware/test` (cc with ASan and UBSan, `-Werror`). Also `python3 firmware/tools/test_gen_sounds.py` (stdlib only). Self-answered: the generator test belongs in the same job, because it guards the committed clips.
3. Firmware build: `idf.py build` in the `espressif/idf` container. Self-answered: pin the tag to `v5.5.2`, the version in `firmware/dependencies.lock`. The `v5.5` tag rewrote the lock file in a local build during #25.
4. The build must not change tracked files. Self-answered: the job fails if `git status --porcelain` shows a change after the build (for example a rewritten `dependencies.lock`).
5. Trigger: `pull_request` to `main` with a `paths` filter on `firmware/**` and the workflow file itself. Self-answered: no push trigger, the same as `server.yml`.
6. Actions pinned to a major version, like `server.yml` (`actions/checkout@v4`).
7. No new dependency in the repo. No secrets.

## Edge Cases
- A PR that touches only `server/`: the firmware workflow does not run.
- A PR that touches only the firmware workflow file: the workflow runs.
- A PR from a fork: the jobs need no secrets, so they run the same way.
- The container runs as root: the checkout must be marked safe for git (`safe.directory`), or `git status` fails.

## Failure Modes
- A host test fails: the job fails and shows the `FAIL:` line.
- The ESP-IDF build fails or warns as an error: the job fails.
- The component registry is down: the build fails. A rerun fixes it. Self-answered: no cache of managed components in this issue.
- The `espressif/idf:v5.5.2` image is gone from Docker Hub: the job fails with a pull error. The fix is a tag change in one place.

## Success Metrics
- On a PR that touches `firmware/`, 2 new checks run and pass on the current main code.
- A PR that touches only `server/` shows no firmware checks.
- The build job takes under 10 minutes.
