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

## Backup, restore and recovery posture

### What is enabled now

- The Neon project is on the Free plan. Its current point-in-time history retention is **21,600 seconds (6 hours)**.
- The staging root branch currently has **no manual snapshots** and **no scheduled snapshot policy**.
- Neon documents that Free allows one manual snapshot, while scheduled snapshot policies are available on paid plans. Manual and scheduled snapshot storage is billed at **$0.09/GB-month**. No snapshot was created during this work to avoid even a small unapproved storage charge.
- The Free project currently has a 10-branch limit. The temporary recovery fork used for the rehearsal has been deleted.
- The separate private evidence bucket is branch-aware. Neon documents copy-on-write object inheritance across branches; the rehearsal confirmed that the private bucket definition is present on a fork. There were no stored objects in the source bucket during that rehearsal, so object-byte restoration by branching was not independently demonstrated. The application-level S3 upload/download/delete path was separately tested end to end.

### Recovery rehearsal completed

A no-snapshot copy-on-write branch-fork rehearsal passed on 2026-12-14:

1. A uniquely named synthetic canary table and row were created temporarily on the staging root branch.
2. A child branch, `staging-backup-restore-rehearsal-20261214`, was created from parent LSN `0/1CAE430`.
3. The child branch reported 36 application/test tables and returned the exact canary marker and checksum.
4. The canary table was dropped from the source staging branch. A subsequent query confirmed it no longer existed on the source, while the child fork still returned the original canary row. This verified point-in-time copy-on-write recovery of database schema and row data.
5. The temporary child branch was deleted. The staging database returned to its normal 35-table schema.

This was a **branch-fork recovery rehearsal**, not a manual snapshot restore, PITR rollback, or an off-platform `pg_dump`/ `pg_restore` test. No snapshot-storage charge was incurred.

### Operational backup plan before production

- Keep Neon PITR enabled and choose a retention window that matches the required recovery-point objective. The current Free window is only six hours.
- For off-platform disaster recovery, create custom-format archives with `pg_dump -Fc` using a direct, unpooled PostgreSQL connection. Restore with `pg_restore` into a separate isolated database and run schema, count, application, and evidence-reference checks.
- Store database archives in a separate private backup destination, not in the public Git repository. Encrypt backups, restrict access, define retention and deletion rules, and record SHA-256 checksums.
- Evidence files need their own backup/retention plan. Database dumps contain evidence metadata and object keys, not the binary objects in the Neon bucket. Back up and verify the private object store separately.
- A real off-platform backup job is not configured yet: it requires an approved private backup destination and credentials held in GitHub/secret storage. Do not add those secrets to source files or commit connection strings.
- The preferred destination is Backblaze B2 (first 10 GB free; its signup page says no credit card is required). The [off-site backup and restore runbook](SHOPVOICE_OFFSITE_BACKUP_RUNBOOK.md) documents its S3 endpoint, bucket-scoped write/read keys, encrypted backup flow, and isolated restore drill. This is preparation only; no account, bucket, credentials, or backup job has been provisioned.
- Before a production cutover, run a full `pg_dump`/ `pg_restore` rehearsal and a separate evidence-object restore test, then measure achieved RPO/RTO.

Neon references: [Backup & restore](https://neon.com/docs/guides/backup-restore), [Backups with pg_dump](https://neon.com/docs/manage/backup-pg-dump), and [Neon Object Storage branching](https://neon.com/docs/storage/overview).

## Monitoring and database observations

- A read-only GitHub Actions monitor is installed at `.github/workflows/shopvoice-staging-health-monitor.yml`; it runs when its script/workflow changes and supports manual dispatch. Its latest verified run passed: [GitHub Actions run 49222418539](https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/49222418539).
- A separate saved **ShopVoice staging watch** runs every six hours in Asia/Kolkata and performs read-only GET checks of the same public health/config/case/homepage endpoints. It is configured to notify only on failures, regressions, or material recovery.
- It checks the live health and config endpoints, PostgreSQL readiness, encrypted voice-confirmation storage, required authentication, anonymous `/api/cases` returning `401`, the staging-only warning marker, and disabled voice/provider configuration. It makes no writes and requires no credentials.
- Monitoring workflow source: `scripts/staging_health_monitor.mjs`.
- The initial and follow-up read-only monitor runs passed: [run 49219428015](https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/49219428015), [run 49219685837](https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/49219685837), and [run 49222418539](https://github.com/Prakash-codeMaker/BolKeResolve/actions/runs/49222418539).
- A read-only Neon diagnostic pass found 35 tables, no currently held locks, and no query running longer than five minutes. Table sizes remain small (largest observed table: `cases`, 32 kB). Autovacuum was not expected to run at the current small row volume.

The six-hour monitor is a basic availability/configuration guard, not an on-call alerting service or a full storage probe. Configure GitHub Actions failure notifications in the account settings used to maintain this repository.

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
