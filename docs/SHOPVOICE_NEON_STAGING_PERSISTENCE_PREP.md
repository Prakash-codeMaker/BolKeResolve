# ShopVoice staging: Neon persistence

**Status:** connected and live on the isolated Render staging service  
**Last verified:** 2026-12-14  
**Staging branch:** `shopvoice-commerce-synthetic-20261213`  
**Live deployment revision:** `0bb20972af62c13c3c16176564593641033f1d8e`

## Active staging infrastructure

### Neon

- Project: `bolkeresolve-shopvoice-staging`
- Project ID: `green-tooth-52557798`
- Branch: `staging` (`br-blue-frost-biattcow`)
- Region: AWS Asia Pacific (Singapore)
- PostgreSQL: 17
- Database: `bolkeresolve`
- Application database role: `bolke_staging`
- Private evidence bucket: `bolkeresolve-evidence-staging`

The Render service is connected to the database using the dedicated `bolke_staging` role. A live Neon query confirmed the connected role and database. The application created 35 tables successfully. The live count check returned **0 users, 0 cases, and 0 evidence rows**. The private evidence bucket is also empty.

### Render

- Service: `bolkeresolve-shopvoice-staging`
- Service ID: `srv-dcfm4qi9lscs739dg2lg`
- URL: https://bolkeresolve-shopvoice-staging.onrender.com
- Region: Singapore
- Plan: Free
- Latest deployment: `dep-dcfnhedg1s2s73b89cb0` (live)

The staging environment has `BOLKE_DATABASE_BACKEND=postgres` and `BOLKE_OBJECT_STORAGE_BACKEND=s3`. Database and storage credentials are stored as Render environment secrets; no secret value or connection string is committed to Git.

The Neon storage credential is scoped only to `storage:read` and `storage:write`. The application uses Neon's documented `AWS_ENDPOINT_URL_S3`, branch endpoint, region, and path-style S3 configuration.

## Application changes

### Database compatibility

- `backend/database.py` adds the opt-in psycopg 3 adapter; SQLite remains the local/test default.
- Qmark parameters are translated outside quoted strings and comments.
- The row wrapper supports named and positional access used by existing code.
- SQLite `INSERT OR IGNORE`, `PRAGMA table_info`, `COLLATE NOCASE`, `BLOB`, and `BEGIN IMMEDIATE` usage is handled by the adapter.
- Schema DDL is split without breaking semicolons inside quoted defaults and tables are created in foreign-key dependency order.
- Remote PostgreSQL requires TLS; non-TLS is permitted only for loopback CI.
- Boolean parameters are adapted to preserve the existing integer-backed schema semantics.

### Shared voice-confirmation transactions

- `backend/main.py` uses the common database connection factory.
- `backend/voice_case_confirmation.py` now uses the same database transaction as the case-creation path.
- PostgreSQL row locks protect single-use transcription attestations and confirmation flows.
- The WhatsApp reminder worker uses the same DB layer and locks reminder claims.
- Voice confirmation storage is ready on the live service, while live voice provider access remains disabled.

### Private evidence storage

- `backend/object_storage.py` supports local disk by default and S3-compatible storage when explicitly enabled.
- Evidence upload, deletion, image analysis, review, archive export, preview, and download paths now use the storage adapter.
- Existing case-owner authorization remains in front of evidence downloads.
- HTTP byte-range support is preserved for media previews; valid ranges return `206`, unsatisfiable ranges return `416`.
- The bucket is private. No public-read bucket or public evidence URL is configured.

## Verification

### Passed

- PostgreSQL 17 CI bootstrapped the full application schema.
- PostgreSQL CI verified qmark translation, row access, conflict handling, schema ordering, metadata lookup, and rollback.
- PostgreSQL CI created voice confirmation tables and exercised encrypted single-use transcription proof persistence through the shared connection.
- Evidence adapter tests passed for local disk and S3-compatible behavior, including path-traversal rejection and Neon's endpoint-variable mapping.
- SQLite remains the default when no backend flag is set.
- The transactional confirmation gate passed on deployment revision `8b517692698e0b27fb925814e1d5b65e645f8998`.
- The staging post-deploy smoke workflow passed on that revision, checking database readiness, encrypted confirmation storage, auth protection, and blocked anonymous case/voice access.
- The latest live health response reports `ok=true`, `database_ready=true`, `voice_confirmation_storage_ready=true`, `mode=staging-auth-protected`, and `authentication_required=true`.
- The live `/api/cases` endpoint returns HTTP `401` without a session.
- The live `/api/config` reports `environment=staging` and `guided_voice_enabled=false`.
- The live private-evidence round-trip workflow passed (`49217499396`): it registered a disposable staging account, created a synthetic case, uploaded a small PDF to the Neon private bucket, downloaded and byte-compared the original, verified an HTTP byte-range response, then deleted the case and account.
- The expanded staging security workflow passed (`49217960750`): two disposable accounts each created a case and private evidence file; cross-tenant case/evidence reads and cross-tenant case deletion were rejected with `404`, while each owner retained access to their own case.
- The same security run confirmed anonymous private-case access returns `401`, missing and hostile `Origin` mutation requests return `403`, malformed PDF signatures return `400`, and unsatisfiable evidence ranges return `416` with `Content-Range`.
- Both tenant accounts, their cases, and their evidence objects were deleted by the workflow's cleanup path. Independent post-run checks again confirmed **0 users, 0 cases, 0 evidence rows, and 0 bucket objects**.

### Known test-suite limitation

A full 424-test SQLite regression run still has three failures in the legacy suite: two Gnani request-format expectations and one demo-documentation phrase assertion. Those same three failures also appeared on the original staging-code baseline. They are not persistence adapter failures. Do not describe the entire repository suite as fully green until those baseline failures are resolved.

The live private bucket has been verified as available and empty after the successful round-trip test. An independent post-run Neon query confirmed **0 users, 0 cases, and 0 evidence rows**; a separate object listing confirmed **0 bucket objects**. The staging S3 path is therefore end-to-end validated for upload, retrieval, byte-range reads, and API-driven deletion. The workflow source is `scripts/staging_storage_roundtrip.mjs`, invoked by `.github/workflows/shopvoice-storage-roundtrip.yml`. The same workflow runs `scripts/staging_tenant_isolation.mjs` to cover tenant isolation, CSRF/Origin rejection, malformed-file handling, and invalid-range behavior.

## Staging safety

The staging HTML contains the staging-only notice marker `STAGING ENVIRONMENT — SYNTHETIC DATA ONLY`. The browser configuration loader makes the notice visible when `/api/config` reports `environment=staging`; the post-deploy smoke workflow checks both the HTML marker and staging config. The notice explains that staging uses a dedicated test database and private evidence bucket, voice input is disabled, and records may be cleared during testing. Do not enter real payment, contact, or identity details.

Current health/configuration confirms:

- Public voice and live speech provider access are disabled.
- No staging `GNANI_API_KEY` is configured.
- Authentication is required.
- The service remains on Render Free; no paid Render plan or upgrade was enabled.
- Neon Free compute can scale to zero after inactivity; the first request may have cold-start latency.

## Production isolation

Production remains separate:

- The production Render service `bolkeresolve` was not changed.
- The production `main` branch was not modified or merged.
- No production credentials were copied into staging.
- No customer records, evidence files, or real personal/payment data were migrated or created.
- No paid plan change or production cutover was performed.

A production migration requires its own Neon project, backup/restore rehearsal, retention policy, monitoring, and an explicit cutover plan. This staging database and storage bucket must not be reused as production infrastructure.
