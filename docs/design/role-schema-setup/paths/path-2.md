# Path 2: declarative SQL template run by psql in a one-shot container
Lens: one reviewed `.sql` file, no Python DB logic for roles.

- Core idea: `ops/db/setup_instance.sql` holds all logic (psql variables, `\gexec`, `format(%I/%L)`). It runs with `psql --single-transaction -v ON_ERROR_STOP=1` from the `postgres:16-alpine` image through a compose `ops` profile. A shell wrapper checks inputs.
- Components: SQL file; wrapper script (checks `DEVICE_ID`, env vars, flags); compose service with profile `ops`; guard block (CREATEROLE, schema owner); gated test that runs the wrapper.
- Flow: (1) wrapper validates, derives names (copied from `names.py`); (2) compose runs psql with secrets from env only; (3) SQL takes the advisory lock, aborts on missing `CREATEROLE` or foreign owner; (4) creates roles and schema if missing; (5) sets role settings, default privileges, usage; (6) commit.
- Fit: privilege logic is short and auditable. Constraint 2 NOT met (new container profile, psql outside the Python stack). Python unit tests and the 90% coverage do not apply.
- Failure modes: handled: rollback, bad input, foreign schema. Partly: psql prints the failing `CREATE ROLE ... PASSWORD` statement. Not handled: a test for "no password in logs" is hard.
- Effort: S to M. Risks: (1) breaks constraint 2; (2) secret leak in psql output; (3) names and lock key exist twice and can drift.
- Choose it when: a psql one-shot service is acceptable and one short SQL file matters most.
