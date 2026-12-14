# ShopVoice staging: Neon persistence preparation

**Status:** persistence adapter implemented on an isolated branch; staging connection gated on CI  
**Date:** 2026-12-14  
**Preparation branch:** `shopvoice-neon-staging-prep`

## Isolated infrastructure created

A separate Neon project has been provisioned for ShopVoice staging:

- Project: `bolkeresolve-shopvoice-staging`
- Project ID: `green-tooth-52557798`
- Region: AWS Asia Pacific (Singapore), matching the Render staging service region
- PostgreSQL: 17
- Branch: `staging` (`br-blue-frost-biattcow`)
- Database: `bolkeresolve`
- Private object-storage bucket: `bolkeresolve-evidence-staging`

The database was verified with a PostgreSQL version/database/role query. The actual Neon database is still empty: the app schema was exercised against an isolated PostgreSQL 17 CI service, not written to this Neon project. The private storage bucket is created and has no application objects.

The Neon organization is on the Free plan. The current published Free allowances include 100 CU-hours per project/month, 1 GB PostgreSQL storage per project, 5 GB Object Storage per project, and 5 GB public network transfer per project/month. Free computes scale to zero after five minutes idle. These are hard limits, not a production capacity guarantee.

## Application changes made on the preparation branch

SQLite remains the default. PostgreSQL and S3-compatible storage require explicit environment flags.

### Database adapter

- Added `backend/database.py` using psycopg 3.
- Adds qmark-to-psycopg placeholder translation which skips literals and comments.
- Provides a mapping/positional hybrid row for the existing query call sites.
- Maps audited `INSERT OR IGNORE` statements to `ON CONFLICT DO NOTHING`.
- Adapts `PRAGMA table_info` to PostgreSQL metadata.
- Orders schema creation by foreign-key dependencies, translates SQLite `BLOB` to PostgreSQL `BYTEA`, and correctly splits SQL scripts containing semicolons inside quoted defaults.
- Requires TLS for remote PostgreSQL; only loopback CI may use non-TLS.
- Preserves SQLite integer-backed booleans by adapting bool parameters to integers.

Opt-in settings:

```ini
BOLKE_DATABASE_BACKEND=postgres
DATABASE_URL=<Neon PostgreSQL connection string>
```

### Shared voice confirmation transactions

- `backend/main.py` routes its main database context through the adapter.
- `backend/voice_case_confirmation.py` now shares that same connection factory when running inside the app.
- PostgreSQL `FOR UPDATE` locks protect single-use transcription attestations and confirmation flows.
- `scripts/send_whatsapp_reminders.py` uses the same database layer and takes a row lock for each reminder claim.
- The create-case path's one-time proof consumption remains in the same transaction as case creation.

### Private evidence storage

- Added `backend/object_storage.py`, with local disk remaining the default and a private S3-compatible backend available behind a flag.
- Evidence uploads, case/account deletion, image analysis, evidence review, exports, previews and downloads now go through the storage abstraction.
- Download authorization continues to run through the existing case-owner check.
- Evidence download responses preserve byte-range support for browser media previews.
- Neon’s documented `AWS_ENDPOINT_URL_S3` environment variable is supported, together with branch-scoped credentials.

Opt-in settings:

```ini
BOLKE_OBJECT_STORAGE_BACKEND=s3
AWS_ENDPOINT_URL_S3=<Neon branch storage endpoint>
BOLKE_S3_BUCKET=bolkeresolve-evidence-staging
AWS_ACCESS_KEY_ID=<branch-scoped storage token id>
AWS_SECRET_ACCESS_KEY=<branch-scoped storage secret>
AWS_REGION=ap-southeast-1
```

A least-privilege Neon credential needs only `storage:read` and `storage:write` on the staging branch. Those credentials have **not** been issued or stored yet.

## Validation status

The PostgreSQL 17 CI integration test has successfully bootstrapped the full application schema, verified voice confirmation tables, and issued/consumed an encrypted one-time speech attestation in a shared PostgreSQL transaction. The database adapter and private object-storage unit tests have also passed.

A full legacy SQLite test suite exposed ten failures in an earlier run. One was a regression introduced by replacing `FileResponse`: byte-range evidence previews returned 200 instead of 206. That has been fixed, and a regression assertion now covers both valid ranges and unsatisfiable ranges. A new full-suite run is checking the fix.

The remaining failures observed in that earlier run were in untouched areas (completion-loop expectations, demo copy, Gnani request-format expectations, semantic reclassification, and visual evidence context). A separate baseline workflow is running against the original staging code to establish whether those failures already exist there. Do not describe the full suite as green until the latest run completes.

## Current Render staging remains unchanged

Render service: `bolkeresolve-shopvoice-staging` (`srv-dcfm4qi9lscs739dg2lg`).

- Render plan remains Free.
- The service still points at `shopvoice-commerce-synthetic-20261213`, not this preparation branch.
- Its existing local data path remains `/tmp/bolkeresolve-staging` and is ephemeral.
- No `DATABASE_URL` or S3 credentials have been added to Render.
- No environment variables were changed and no deploy was triggered.
- No production service, production secret or customer data was accessed or changed.

The next staging-only step, after the latest CI gate passes, is to connect this Render staging service to the dedicated Neon database and private bucket, deploy the preparation branch once, and run the existing post-deploy smoke checks. Public voice remains disabled until a separate staging Gnani key is available.

## Production remains a separate cutover

Do not point `bolkeresolve.onrender.com` at this staging project. Production needs its own database/storage project, backup/restore and retention policy, migration rehearsal, monitoring, email verification, and a separate cutover plan. No paid Render upgrade or production migration is included here.

## Explicit non-actions

No customer records were migrated or created, no real evidence was uploaded, no voice-provider calls were made, no production branch or service was changed, and no paid plan was enabled. Connection strings and credentials must stay out of Git and public logs.
