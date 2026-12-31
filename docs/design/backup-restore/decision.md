# Decision: backup and restore (issue #34)

## Context
Issue #34 asked for a backup script (`pg_dump` plus Qdrant snapshot) and a restore test. A first build added about 960 lines of Python, two CLIs, a client layer in the image, two compose services and 6 integration test files. It passed all gates (1170 unit tests, 103 integration tests on throw-away containers).

## Decision (2026-11-30, the user)
Drop the built-in backup. The application is not a backup tool, and the code is a maintenance cost. The deliverable is the guide `docs/guides/backup.md`: plain `pg_dump`, `pg_restore`, `psql` and Qdrant snapshot commands, with links to the official docs.

## Scope change
- Removed: `ota-backup`, `ota-restore-check`, the pre-migration dump inside `migrate`, `pg_dump` in the image, the `backup` and `qdrant-test` compose services, the CI Qdrant service, and the design artifacts that only described that code.
- The pre-migration dump from rule 8 of `docs/design/alembic-migrations/decision.md` is now a manual step in the guide. `migrate` does not run it. This is accepted by the user.
- The built code is in git history: commit 7eadc1c on the branch `feat/backup-restore` (PR #84 history). Use it as a reference if a built-in backup is wanted later.

## What stays from the first build (verified on a real server)
- The dump command: `pg_dump -n ota_<id> -Fc --no-owner --no-acl`, run as the app role.
- The restore pipeline: `pg_restore -f -`, drop `SET transaction_timeout` (client 17, server 16) and `CREATE SCHEMA`, prepend `SET ROLE ota_<id>_owner;`, then `psql -X -v ON_ERROR_STOP=1 --single-transaction`. The owner has no `CREATE` on the database, so the restore runs as the admin.
- Qdrant snapshot calls: create with `wait=true`, download, delete the server copy, restore by `snapshots/upload?priority=snapshot`.
- Qdrant `v1.15.0` and `pg_dump` 17.12 against Postgres 16 worked.

## Consequences
- No new code, dependency, image layer or container.
- The restore test is a manual monthly owner step. No automated proof in CI.
- OPEN: the home stack Postgres and Qdrant versions (inherited). The guide says to check `pg_dump` against the server version.
- OPEN: off-site copy and encryption.
- Follow-up: a logging hierarchy and config for all CLIs and the server (review finding on `basicConfig` copies). Tracked as a separate issue.

## Update 2026-12-31 (issue #160)
The user asked for an automatic nightly backup, so "no built-in backup" no longer holds. To keep the cost low:
- One shell script (`backup/backup.sh`) in its own small image on `postgres:16-alpine`, not Python in the server image. `pg_dump` has the version of the stack's Postgres.
- One compose service, behind the profile `backup`. It is off by default because the owner must choose the directory.
- `migrate` still makes no dump. The restore stays a manual step, and CI runs the restore commands of the guide.
