# ShopVoice staging: Neon persistence preparation

**Status:** infrastructure prepared; application migration not yet enabled  
**Date:** 2026-12-14  
**Code base:** `shopvoice-commerce-synthetic-20261213` at `3ae92da88e463dd6b51a8e6727edec3e9e989f8c`

## Isolated infrastructure created

A separate Neon project has been provisioned for ShopVoice staging:

- Project: `bolkeresolve-shopvoice-staging`
- Project ID: `green-tooth-52557798`
- Region: AWS Asia Pacific (Singapore), matching the Render staging service region
- PostgreSQL: 17
- Default branch: `staging` (`br-blue-frost-biattcow`)
- Database: `bolkeresolve`
- Private object-storage bucket: `bolkeresolve-evidence-staging`

The new database was queried successfully (`SELECT version()`, current database and role); it reported PostgreSQL 17.12. The database has no application tables yet. The private bucket exists and is not connected to the application.

The Neon organization is on the Free plan. Current published Free allowances include 100 CU-hours per project per month, 1 GB of Postgres storage per project, 5 GB of Object Storage per project, and 5 GB of public network transfer per project per month. Free compute scales to zero after five minutes of inactivity. These are hard limits: hitting them can suspend compute or block storage growth; do not treat them as a production capacity guarantee. Object Storage is available in Singapore.

## Current staging remains unchanged

Render service: `bolkeresolve-shopvoice-staging` (`srv-dcfm4qi9lscs739dg2lg`).

- Service remains on Render Free.
- The existing staging `BOLKE_DATA_DIR` is `/tmp/bolkeresolve-staging`, which is ephemeral.
- A read-only environment-name audit found no `DATABASE_URL` or S3 credentials on the service.
- No Neon credentials have been issued.
- No environment variable was changed and no new Render deploy was triggered.
- No production service, production secret, or customer data was accessed or changed.

The app must not be pointed at Neon until the PostgreSQL and object-storage adapters pass CI and staging smoke tests. The staging synthetic-data warning and auth gates remain in force.

## Why a URL-only switch is unsafe

The current application has a broad SQLite dependency, not just one database connection:

1. `backend/main.py` contains approximately 279 `.execute()` call sites plus SQLite-specific bootstrap and schema migrations.
2. The schema initializer uses `executescript`, `PRAGMA table_info`, `COLLATE NOCASE`, and SQLite-specific WAL/configuration pragmas.
3. Queries use SQLite `rowid` ordering in multiple locations and `INSERT OR IGNORE` in several workflows.
4. A transaction path uses `BEGIN IMMEDIATE`; PostgreSQL needs explicit row locks/appropriate isolation to preserve its race-prevention semantics.
5. `backend/voice_case_confirmation.py` creates its own SQLite connections to the same SQLite file. It must move behind the shared database abstraction; changing only `get_db()` would leave confirmation state on local disk.
6. `scripts/send_whatsapp_reminders.py` has its own SQL transaction and `INSERT OR IGNORE` dependency.
7. Evidence binaries are currently written to and served from `UPLOAD_DIR` on the local filesystem. Migrating relational rows alone would leave uploaded evidence ephemeral and could break exports/downloads.

## Required implementation sequence

### 1. Add a backend database abstraction (behind an opt-in environment flag)

- Preserve SQLite as the default for local development and existing unit tests.
- Add psycopg 3 with TLS verification and a pooled Neon connection URL for the deployed PostgreSQL path.
- Provide a compatible row object supporting both named and positional access, and convert parameter placeholders safely (not with a blind string replacement).
- Port schema creation and incremental migrations to explicit PostgreSQL DDL/migrations.
- Replace `rowid` ordering with deterministic primary-key tie-breakers.
- Replace case-insensitive email handling with PostgreSQL-safe uniqueness and lookups.
- Translate `INSERT OR IGNORE` into explicit `ON CONFLICT DO NOTHING`.
- Review `BEGIN IMMEDIATE` code and add PostgreSQL row locks where needed.
- Refactor voice confirmation storage to use the same shared transaction/connection layer.

### 2. Move evidence files to private object storage

- Add a storage abstraction supporting local disk (default) and private S3-compatible storage (opt-in).
- Use least-privilege, branch-scoped Neon credentials; keep secrets only in Render's secret environment variables.
- Store object keys, not credentials or public URLs, in database rows.
- Keep evidence private; authorize through the existing case-owner check before downloading or issuing short-lived presigned URLs.
- Preserve file hashes, original filenames, MIME validation, export packaging and deletion semantics.
- Keep the staging warning and evidence-retention disclosure.

### 3. Validate before wiring staging

- Add PostgreSQL CI service coverage and run the complete existing suite against both SQLite and PostgreSQL.
- Add tests for concurrent one-time confirmation consumption, duplicate webhook delivery, owner scoping, reminder claims, uploads/downloads, and export integrity.
- Test an empty database bootstrap and repeatable migrations.
- Add CI assertions that staging must have a PostgreSQL URL and private object-storage config only after the opt-in flag is enabled.
- Only after those gates pass, issue scoped database/storage credentials, inject them into the staging Render service, deploy once, and run the existing post-deploy smoke workflow.

### 4. Production remains a separate cutover

Do not point `bolkeresolve.onrender.com` at this staging project. Production needs its own database/storage project, backup/restore and retention policy, migration rehearsal, monitoring, email verification, and a specific cutover plan. No production migration or paid Render plan change is included here.

## Explicit non-actions

This preparation does **not** create or migrate customer records, enable voice-provider calls, upload real evidence, change the production service, alter `main`, enable a paid plan, or configure live customer data. No credentials or connection strings belong in this document or in Git.
