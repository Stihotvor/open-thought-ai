# Path 1: library function plus thin CLI in `ota_server.db`
Lens: same shape as `migrate()` and `ota-migrate`.

- Core idea: `setup_instance(settings, ...)` in `db/setup.py` does all role and schema work in one transaction under the advisory lock key of `migrate`. A thin CLI `ota-db-setup` parses flags, loads settings and maps errors to exit codes.
- Components: `setup.py` (`setup_instance`, `SetupError`, step helpers); settings with `OTA_ADMIN_DATABASE_URL` and two password env vars as `SecretStr`; role names in `names.py` (`ota_<id>_owner`, `ota_<id>_app`, assumption); CLI with `--rotate-passwords` and `--harden-public` only; injected `connect` for unit tests.
- Flow: (1) load and validate settings, no connection on failure; (2) connect and check `CREATEROLE`; (3) take the lock; (4) create roles if missing, set `search_path` and timeouts; (5) create the schema owned by the owner role, refuse a foreign owner; (6) `GRANT USAGE` and `ALTER DEFAULT PRIVILEGES FOR ROLE owner`, then commit.
- Fit: Python and psycopg only (constraint 2 met). Unit tests with a fake connection plus gated integration tests. Counts in coverage.
- Failure modes: handled: rollback, URL-free logs, password-safe errors (`from None`), foreign schema, missing `CREATEROLE`, parallel runs. Not handled: the password can show in the Postgres statement log (documented in the guide).
- Effort: S to M. Risks: (1) password in the server statement log; (2) lock type must match `migrate` (session lock vs xact lock); (3) default privileges only cover objects the owner role creates.
- Choose it when: the smallest change that matches the existing code and tests matters most.
