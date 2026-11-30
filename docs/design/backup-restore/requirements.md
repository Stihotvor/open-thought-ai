# Requirements: backup and restore (issue #34)

Source: `docs/data-model.md` (Backup, Isolation per instance), `docs/delivery-plan.md` (M5). See `decision.md`: the scope is documentation only.

## Goals
- The owner can back up one instance (Postgres schema and Qdrant collections) with standard tools.
- The owner can test a restore on throw-away services.
- RPO 24 h. RTO 1 h.

## Constraints
- Names follow `ota_<id>` (schema), `ota_<id>_app` and `ota_<id>_owner` (roles), `ota_<id>_mem_<model_tag>` (Qdrant).
- Secrets are never in the command line. The guide says to use `~/.pgpass` or `PGPASSWORD`.
- No change to code, image or compose.

## Success
- `docs/guides/backup.md` holds the dump, snapshot, restore and monthly test steps.
- `docs/data-model.md` points to the guide.
