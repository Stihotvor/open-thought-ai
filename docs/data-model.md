# Data model

Postgres (existing instance, version ≥ 15) and Qdrant (existing, 1.x).
OPEN: confirm the exact Postgres and Qdrant versions on the home stack.

## Isolation per instance
- `DEVICE_ID` must match `^[a-z0-9_]{1,40}$`. The server refuses to start otherwise.
- Schema `ota_<device_id>`, owned by the owner role `ota_<device_id>_owner`. The owner role runs `migrate` (DDL). It needs no `CREATE` on the database.
- The app role `ota_<device_id>_app` runs the server. It has `USAGE` on the schema (never `CREATE`) and DML on the tables. It is not a member of the owner role.
- URLs: the server gets the app URL from `.env`. `migrate` gets the owner URL from `.env.migrate`. The server never sees the owner URL.
- Both roles are `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT`. Role names are cluster-wide.
- Default privileges: `ALTER DEFAULT PRIVILEGES FOR ROLE <owner> IN SCHEMA` gives the app role DML on new tables and `USAGE, SELECT, UPDATE` on new sequences.
- `ota-db-setup` creates the roles and the schema. See `docs/guides/db-setup.md`. The two `REVOKE` statements on shared objects are manual.
- Names are built in one function and quoted with `psycopg.sql.Identifier`.
- Connection: `search_path=ota_<device_id>` per connection. Pool `pool_size=2, max_overflow=3`. For web pages, use short-lived direct connections (read-only transactions, at most 3 at once).
  Budget: N instances × 5 ≤ `max_connections` − other users.
- Role timeouts on the app role: `statement_timeout=10s` and `idle_in_transaction_session_timeout=30s`. Both roles get `search_path`.
- Qdrant: collection `ota_<device_id>_mem_<model_tag>`. Per-instance API key if the Qdrant version supports JWT RBAC; otherwise one shared key (accepted risk, documented).

## Migrations
- Alembic with `version_table_schema=ota_<device_id>`. The migration files hold no schema name. `migrate` sets `search_path` for its own session.
- Upgrade runs as a separate one-shot compose service (`migrate`) before `server`.
- The lock comes before the schema. `migrate` takes a two-key advisory lock `pg_try_advisory_lock(<fixed int4>, hashtext('ota_<device_id>'))` (polled for up to 5 minutes), and only then creates the schema if it is missing.
- In production `ota-db-setup` (#33) creates the schema, so `migrate` needs no CREATE privilege. In dev and CI `migrate` needs CREATE on the database.
- After it takes the lock, the migration session sets `statement_timeout=30min` and `idle_in_transaction_session_timeout=10min`.
- `migrate` connects directly to Postgres (one connection, no pooler).
- Models have no schema names. CI checks `upgrade`, `downgrade` and `upgrade` again.
- The first migration seeds the built-in device `mcp_server` row (named `device`) and the single `settings` row (`DEFAULT VALUES`).
- `settings` defaults: `language 'en'`, `voice ''`, `system_prompt ''`, `volume 50` (all NOT NULL).

## Tables
```mermaid
erDiagram
  conversation ||--o{ turn : "has (ON DELETE CASCADE)"
  mcp_server ||--o{ tool : "exposes (ON DELETE CASCADE)"
  conversation { uuid id PK
    timestamptz started_at
    timestamptz ended_at }
  turn { bigint id PK
    uuid conversation_id FK
    text role
    text content
    jsonb tool_calls
    bool truncated
    text provider_model
    int latency_ms
    text error_code
    timestamptz created_at }
  settings { bool id PK
    text language
    text voice
    text system_prompt
    int volume
    int retention_days
    int memory_retention_days
    int speech_cap_s
    int audit_retention_days
    timestamptz updated_at }
  mcp_server { uuid id PK
    text name UK
    text transport
    text url
    jsonb secret_headers
    bool enabled
    int timeout_s
    timestamptz created_at }
  tool { uuid id PK
    uuid mcp_server_id FK
    text name
    text schema_hash
    bool enabled
    bool confirm
    timestamptz approved_at
    timestamptz seen_at }
```

## Who writes history
- A `conversation` row is made with the first turn of a device connection, and with the first turn after 30 minutes of silence. `ended_at` is set after those 30 minutes or when the connection closes. It stays null after a crash. The chat memory of the model does not change with it: it lasts for the connection.
- One turn makes two `turn` rows: `user` (the transcript) and `assistant` (the part of the reply that the device got). `truncated` marks a reply that ended early: cap, abort or error.
- The `assistant` row also holds these values. They are null on the `user` row.
  - `error_code` (migration 0009): why the turn failed, one of the error codes in `docs/protocol.md`. A turn that failed after speech to text and before any audio has an empty `content` and this code. A reply that broke off has its text, `truncated` and this code.
  - `latency_ms`: the time from the end of the speech to the first audio, the same value as in the `turn.latency` log line. Null without audio.
  - `provider_model`: the chat model of the answer. Null when no chat model answered: a failed turn, "continue", or the answer to a confirmation question.
  - `tool_calls`: a list of `{"name", "result"}`, null without calls. `result` is `ok`, an error code such as `tool_timeout`, `confirm_required` (the call waits for a yes; the turn with the yes has its own entry), or `unfinished` (the turn ended while the call ran). The arguments and the text that a tool returned are never stored.
- Not stored: a turn that failed before or during speech to text (there is no question), and a turn that the user stopped before the first audio.
- The write runs in the background after the reply. A database error is logged and never breaks a turn.

## Constraints (first migration)
- `uuid DEFAULT gen_random_uuid()`. `turn.id bigint GENERATED ALWAYS AS IDENTITY`.
- All timestamps `NOT NULL DEFAULT now()` (except `ended_at`, `approved_at`).
- `turn.role NOT NULL CHECK (role IN ('user','assistant','tool'))`. `CHECK (content IS NOT NULL OR tool_calls IS NOT NULL)`. `latency_ms >= 0`.
- `conversation`: `CHECK (ended_at IS NULL OR ended_at >= started_at)`.
- `settings`: single row, `id boolean PRIMARY KEY DEFAULT true CHECK (id)`.
  `language CHECK (language IN ('en','pl','uk'))`, `volume 0..100`,
  `retention_days 1..3650 DEFAULT 90`, `memory_retention_days 1..3650 DEFAULT 365`, `speech_cap_s 5..600 DEFAULT 60`, `audit_retention_days 30..3650 DEFAULT 365` (migration 0004).
  New settings arrive by migration.
- Ignored env vars: the server no longer reads `OTA_LANGUAGE`, `OTA_VOLUME` and `OTA_TTS_VOICE`. Old `.env` files still work, but these values do nothing. `language`, `voice`, `system_prompt`, `volume` and `speech_cap_s` come from the `settings` row. The server reads it at startup and after each save on the Settings page: a new volume goes to the device at once (`settings.update`), and the other values apply from the next turn. A change made with SQL needs a restart, or a save on the Settings page. The volume default moves from 60 to 50 for installs that never set it. Only the `latency_run` tool keeps `OTA_TTS_VOICE`.
- `mcp_server.transport CHECK (transport IN ('device','stdio','sse','streamable_http'))`.
  `CHECK ((transport='device') = (url IS NULL))`. Unique partial index: only one `device` row.
- A `mcp_server` row with a non-empty `url` is managed on the web page. The registry sync writes `url ''` for the servers of the servers file. For a managed server the sync updates only `tool.seen_at`. Its `tool` rows are the allowed tools: `enabled=true`, `schema_hash` is the pin, `confirm=false` means "runs without asking".
- `mcp_server.timeout_s int DEFAULT 10 CHECK 1..60` (migration 0008).
- `secret_headers` = `{ "Header-Name": "MCP_SECRET_<NAME>" }`, `CHECK (jsonb_typeof(secret_headers)='object')`.
  Values must be env names with the `MCP_SECRET_` prefix. Secret values never enter Postgres.
- `tool`: unique `(mcp_server_id, name)`. New tools: `enabled=false`, `confirm=true`. `schema_hash` change → `enabled=false`, re-approval in UI.
- Indexes: `turn (conversation_id, id)`, `conversation (coalesce(ended_at, started_at), id)` named `ix_conversation_last_activity_id` (migration 0002 replaced `ix_conversation_last_activity`). A failed concurrent build leaves an INVALID index: check `pg_index.indisvalid` and drop it before a retry.
- `admin_audit` (migration 0003): `id bigserial`, `ts timestamptz`, `event` (CHECK in `login_ok`, `login_failed`, `lockout`, `logout`, `reauth_ok`, `reauth_failed`, `csrf_rejected`, `audit_purge`; migration 0005 added the last; 0006 added `settings_changed`, `token_regenerated`, `tool_deleted` and `admin_unlocked`; 0007 added `history_deleted`; 0008 added `mcp_server_added`, `mcp_server_changed`, `mcp_server_deleted` and `mcp_tools_changed`), `client_ip inet`, `detail jsonb` (keys `reason`, `locked_for`, for a summary of failed logins `reason` = `rate_limited` with `count`, `ips`, `since`, `until`, and for `audit_purge` the keys `days`, `effective_days`, `deleted`; `history_deleted` has `deleted`, the number of conversations). The app role has INSERT and SELECT only: the migration revokes UPDATE, DELETE and TRUNCATE. Retention: the function `purge_admin_audit(batch, dry_run)` (migration 0004, SECURITY DEFINER, owned by the owner role) deletes rows older than `audit_retention_days`, never younger than 30 days, in batches of at most 500. The `ota-retention` call runs it after the conversation phase. The app role may only EXECUTE it. Migration 0005 makes the function insert one `audit_purge` row in the same transaction as each batch that deleted rows. The row holds the setting, the effective days and the deleted count. A run that deletes nothing and a dry run write no row. The row is younger than 30 days, so a purge never removes its own trace. The app role has no TRIGGER privilege on `admin_audit` (`ota-db-setup` revokes it). The retention job logs a warning when the effective days differ from the days of the last `audit_purge` row.

## Retention and deletion
- Daily job deletes **whole conversations** where `coalesce(ended_at, started_at) < now() - retention_days`, in batches of 500. Turns go by cascade.
- Job rules:
  - The cutoff is `now() - retention_days` and is read once per run. The test is strict `<`: a row exactly at the cutoff stays.
  - A conversation with `ended_at` null uses `started_at` for its age.
  - Each batch is one transaction of at most 500 rows. It starts with a transaction-level advisory lock (`pg_try_advisory_xact_lock`). A busy lock ends the run with `busy`.
  - The batch picks rows with `FOR UPDATE SKIP LOCKED`. A row locked by another transaction is skipped. It goes in a later batch or run. So `ok` does not mean that no expired row is left.
  - Catch-up after downtime: the conversation phase has no batch limit. One run deletes the whole backlog in batches of at most 500. A run that ends `busy` or `failed` keeps its committed batches and leaves the rest for the next run.
  - Error 23503 (foreign key violation) can occur only on the side that inserts a turn (READ COMMITTED): the insert waits for the delete of its conversation and then fails. The delete itself cannot raise it, because turns go by cascade. The turn writer handles this error: it stores the turn in a new conversation.
- Audit phase: after the conversation phase, the job calls `purge_admin_audit` for `admin_audit`. The 30 day floor holds whatever the setting says. One run does at most 200 batches. `ota-retention --dry-run` counts the rows and deletes nothing.
- Accepted risk: the app role can UPDATE `settings`, so a thief can lower `audit_retention_days` to 30 and call the function. Rows older than 30 days then go. Rows younger than 30 days stay. Each purge now leaves an `audit_purge` row and the job logs a warning when the days change, so the attack is no longer silent. Option (b2) in `docs/design/audit-retention/decision.md` removes this risk.
- Memory facts older than `memory_retention_days` are deleted by the server, 60 s after its start and then once a day (index on `created_at`). `ota-retention` does not touch Qdrant.
- UI action "Forget everything" (History page, `POST /history/forget`), after the admin password:
  - It deletes every conversation, and the turns by cascade, in one transaction with a `history_deleted` audit row. It uses DELETE, not TRUNCATE: the app role has no TRUNCATE right.
  - Before the delete, the server clears the chat memory of the connected device, the turns that wait for the database and the text kept for "continue". So no turn from before the click comes back. A reply that plays at that moment plays on, but is not stored.
  - When the delete fails, the page answers 503. The database rows stay, but the chat memory is already cleared.
  - Database backups made earlier still hold the history, for `OTA_BACKUP_KEEP_DAYS` days (default 7) with the nightly backup.
  - It also deletes all Qdrant collections of this device and the words that wait to be learned. A turn that runs at that moment teaches nothing.
  - When Qdrant does not answer, the conversations are deleted anyway and the page answers 503 with a text that says the long-term memory is still there. Send the form again when Qdrant is back.
  - With long-term memory turned off (no `OTA_QDRANT_URL`), the server cannot reach Qdrant, so facts from before stay there.
- Tools not seen for 30 days are shown as stale; the admin deletes them.

## Memory (Qdrant)
- Off without `OTA_QDRANT_URL`. Guide: `docs/guides/memory.md`. Needs Qdrant 1.10 or newer.
- Facts only from **user** turns, never from a reply or from tool output. After `OTA_MEMORY_IDLE_S` seconds (default 60) without a turn, the chat model reads all that the user said since the last time and answers with short facts, one per line. Words that are not learned yet are lost on a restart. An answer to a confirmation question and "continue" are not read.
- One point per fact: a vector and the payload `text` and `created_at`. The id comes from the text, so the same fact is stored once, with its newest date. A changed fact is a new point: the chat model gets the dates and is told that the newest is right.
- Before each chat call the server embeds the question and adds the 5 nearest facts to the newest user message. This takes at most 2 s. A failure means no facts for that turn.
- One pinned embedding model, no provider fallback for embeddings. The collection name carries the model tag and the collection holds the vector size, so no `memory_meta` table is needed. The server checks both at startup. A collection of another model or another size turns the memory off, with an error in the log and a line on the Status page. `ota-memory-reindex` moves the facts to the new model.
- `Memory.clear()` deletes all memory collections of the device and the words that are not learned yet.

## Redis
Not used in the MVP. Pending "continue" text and confirm state live in server memory (one device per instance). Removed from required services.

## Backup
- Nightly `pg_dump -n ota_<device_id> -Fc --no-owner --no-acl`, then a Qdrant snapshot of each memory collection of the device. The compose service `backup` (profile `backup`, off by default) does this and deletes old files. RPO 24 h. RTO target 1 h.
- Make a backup by hand before each migration (#34): `docker compose run --rm --no-deps backup now`.
- Monthly restore test into a scratch database and collection. Commands: `docs/guides/backup.md`.
