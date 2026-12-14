# ShopVoice staging off-site backup and restore runbook

**Status:** preparation only — no independent backup destination is provisioned and no backup job is enabled.
**Scope:** staging only. Never point this procedure at production.
**Last updated:** 2026-12-14

## Why this is separate from Neon branching

Neon point-in-time history and branch forks are useful recovery mechanisms, but they are not an independent off-site copy. The PostgreSQL database and evidence objects must be backed up separately: a database dump contains evidence metadata and object keys, not the binary files stored in the private evidence bucket.

The staging project currently has six hours of Neon point-in-time history. No paid Neon snapshot or scheduled backup was enabled. The temporary branch-fork rehearsal was not a pg_dump/pg_restore test and did not verify restoration of evidence-object bytes.

## Required destination controls

## Preferred provider: Backblaze B2

Firecrawl checked the official Backblaze B2 pricing, S3 API, app-key and sign-up pages on 2026-12-14. B2 is the preferred first destination for this project because its signup page explicitly says **no credit card required**, and the pricing page states the first **10 GB of storage is always free**.

- Current published starting rate above the free allowance: **$6.95/TB/month**.
- Egress is free up to **3× the average monthly stored data**; excess egress is billed at the published rate. This makes occasional restores inexpensive while keeping the first 10 GB free.
- Backblaze advertises free transactions and no minimum file size or storage-duration fees.
- B2 supports the S3-compatible API used by the existing backup command pattern. The endpoint is region-specific, in the form `https://s3.<region>.backblazeb2.com`; copy the exact endpoint and region code shown for the chosen bucket.
- Create a standard application key scoped to the backup bucket and the `shopvoice-staging/` file prefix. Use separate **Write Only** and **Read Only** keys for upload and read-back verification. Do not use the account master key. Backblaze shows an application key secret only once; store it directly in the protected GitHub Environment.
- Select an available bucket region outside the current Neon AWS Singapore region. This staging-only backup contains synthetic data; do not use it for customer/production data until data-location and privacy approvals have been completed.

Cloudflare R2 is a technically sound alternative with a 10 GB-month free Standard allowance and no egress charges, but its official setup guide requires an R2 subscription checkout before an API token can be created. B2 is the simpler first choice under the no-credit-card/no-surprise-charge constraint. Revisit R2 only if B2's available regions or access requirements are unsuitable.

Official links: [B2 pricing](https://www.backblaze.com/cloud-storage/pricing), [S3-compatible API](https://www.backblaze.com/docs/cloud-storage-s3-compatible-api), [scoped app keys](https://www.backblaze.com/docs/cloud-storage-create-and-manage-app-keys), [AWS CLI integration](https://www.backblaze.com/docs/cloud-storage-use-the-aws-cli-with-backblaze-b2), and [free signup](https://www.backblaze.com/sign-up/cloud-storage?referrer=pricing).

Before enabling automation, select a private S3-compatible bucket that is:

- In a different provider/account from the Neon project and preferably in a different region.
- Configured for private access with public access blocked.
- Configured with bucket-side encryption, versioning, and a documented retention/deletion policy.
- Dedicated to this staging backup; do not reuse the live evidence bucket.
- Accessible through a narrowly scoped backup identity. The writer needs object upload and read-back verification; it must not need bucket administration or delete permissions.
- Covered by an approved storage budget. Do not create the destination or enable billing until the owner approves the provider, region, retention, and price.

Use client-side encryption before upload as well as destination-side encryption. An age public recipient can be stored as a non-secret GitHub Actions variable; keep the matching private identity offline in an approved secret manager or encrypted operator vault. Never store the private identity in the repository or beside the backups.

## Secret and variable contract

After the destination is approved, create a protected GitHub Environment named shopvoice-staging-backups. Require reviewer approval for jobs that access it. Store the following values as environment secrets, not repository files:

| Name | Purpose |
|---|---|
| STAGING_DATABASE_URL_DIRECT | Direct, unpooled TLS PostgreSQL connection for staging pg_dump; never use the application connection string from source code |
| NEON_S3_ENDPOINT_URL | Neon branch-aware S3 endpoint for the staging object store |
| NEON_S3_REGION | Region required by the source object-store endpoint |
| NEON_S3_BUCKET | bolkeresolve-evidence-staging |
| NEON_S3_ACCESS_KEY_ID | Dedicated read-only/list credential for source evidence objects; do not reuse the application's write-capable Neon key |
| NEON_S3_SECRET_ACCESS_KEY | Secret half of the source evidence credential |
| BACKUP_S3_ENDPOINT_URL | Endpoint of the separately approved backup provider |
| BACKUP_S3_REGION | Destination region |
| BACKUP_S3_BUCKET | Dedicated private off-site backup bucket |
| BACKUP_S3_WRITE_KEY_ID | B2 application key ID scoped to the destination bucket and `shopvoice-staging/` prefix with **Write Only** access |
| BACKUP_S3_WRITE_APP_KEY | B2 application key secret; shown once when created |
| BACKUP_S3_READ_KEY_ID | Separate B2 application key ID with **Read Only** access to the same bucket/prefix |
| BACKUP_S3_READ_APP_KEY | Secret half of the read-only verification key |
| BACKUP_S3_REGION | Exact B2 region code for the bucket |
| BACKUP_S3_ENDPOINT_URL | Exact region-specific endpoint, `https://s3.<region>.backblazeb2.com` |

Store BACKUP_AGE_RECIPIENT as a non-secret Actions variable. It is the public age recipient used to encrypt archives. Keep the corresponding private identity out of GitHub Actions; restore should require a separate operator-controlled decryption step.

Do not reuse Neon S3 credentials for the external destination. Do not print environment variables, connection strings, access keys, or decrypted content in CI logs.

## Backup job sequence

The job should run only against the explicit staging environment and fail closed if any required secret or variable is absent. Use pinned, reviewed versions of PostgreSQL client tools, AWS CLI, and age. Give the workflow only contents: read and access to the protected backup environment.

1. Validate that the database hostname and database name are the expected staging target. Confirm current_database(), current_user, and pg_is_in_recovery() before dumping. The connection must use TLS and a direct, unpooled endpoint.
2. Create a custom-format archive with pg_dump --format=custom. Pipe it directly into age encryption so an unencrypted database dump is never written to disk.
3. Use a separately issued Neon read-only backup credential and source endpoint to copy the private evidence bucket into a short-lived runner workspace. Do not use the application's storage credential, which also has write scope. Generate a per-object SHA-256 manifest, create a deterministic archive, and encrypt it with the same public recipient.
4. Upload the encrypted database and evidence archives to the separate destination under a unique UTC timestamp/prefix. Do not upload plaintext dumps or evidence files.
5. Download both encrypted objects to a second temporary path and compare SHA-256 checksums with the uploaded files. Confirm the database archive can be decrypted by an offline restore operator and parsed by pg_restore --list; do not put the private decryption identity in CI just to perform this test.
6. Delete the runner workspace at job exit. Do not publish archives as GitHub Actions artifacts, commit them, or place them in the application bucket.
7. Record the run ID, timestamp, encrypted object keys, byte sizes, checksums, source database identity, and success/failure. Never record secret values.

The workflow should not use a destructive sync option such as --delete, and routine backup runs must never delete prior backup objects. Apply retention through the destination lifecycle policy after the retention period is approved. Because the database and evidence bucket do not share a transaction, coordinate a short read-only/maintenance window for the two captures so the database metadata and object bytes represent a consistent backup point. The staging application does not currently provide an atomic cross-store backup snapshot.

## Operator command pattern

This is a command pattern for a reviewed operator script, not an active workflow. Run it only in an ephemeral, access-controlled environment after setting the approved secrets. Install and pin pg_dump/pg_restore, AWS CLI, and age first.

    set -euo pipefail
    umask 077
    WORK="$(mktemp -d)"
    trap 'rm -rf "$WORK"' EXIT

    : "${STAGING_DATABASE_URL_DIRECT:?missing direct staging database URL}"
    : "${BACKUP_AGE_RECIPIENT:?missing age public recipient}"
    : "${BACKUP_S3_ENDPOINT_URL:?missing external backup endpoint}"
    : "${BACKUP_S3_BUCKET:?missing external backup bucket}"

    pg_dump --format=custom "$STAGING_DATABASE_URL_DIRECT" |
      age -r "$BACKUP_AGE_RECIPIENT" > "$WORK/database.dump.age"

    mkdir -p "$WORK/evidence"
    env AWS_ACCESS_KEY_ID="$NEON_S3_ACCESS_KEY_ID" \
      AWS_SECRET_ACCESS_KEY="$NEON_S3_SECRET_ACCESS_KEY" \
      AWS_REGION="$NEON_S3_REGION" AWS_EC2_METADATA_DISABLED=true \
      aws --endpoint-url "$NEON_S3_ENDPOINT_URL" s3 sync \
      "s3://$NEON_S3_BUCKET" "$WORK/evidence" --only-show-errors

    (cd "$WORK/evidence" && find . -type f -print0 | sort -z | xargs -0 -r sha256sum) \
      > "$WORK/evidence.SHA256SUMS"
    (cd "$WORK" && tar -czf - evidence evidence.SHA256SUMS) |
      age -r "$BACKUP_AGE_RECIPIENT" > "$WORK/evidence.tar.gz.age"

    (cd "$WORK" && sha256sum database.dump.age evidence.tar.gz.age > SHA256SUMS)

    # Use one stable prefix for the entire database/evidence backup set.
    PREFIX="shopvoice-staging/$(date -u +%Y%m%dT%H%M%SZ)-${GITHUB_RUN_ID:-manual}-${RANDOM}"

    # Upload encrypted files only; read each object back and compare its bytes.
    for FILE in "$WORK/database.dump.age" "$WORK/evidence.tar.gz.age" "$WORK/SHA256SUMS"; do
      NAME="$(basename "$FILE")"
      KEY="$PREFIX/$NAME"
      env AWS_ACCESS_KEY_ID="$BACKUP_S3_WRITE_KEY_ID" \
        AWS_SECRET_ACCESS_KEY="$BACKUP_S3_WRITE_APP_KEY" \
        AWS_REGION="$BACKUP_S3_REGION" AWS_EC2_METADATA_DISABLED=true \
        aws --endpoint-url "$BACKUP_S3_ENDPOINT_URL" s3 cp "$FILE" \
        "s3://$BACKUP_S3_BUCKET/$KEY" --only-show-errors
      env AWS_ACCESS_KEY_ID="$BACKUP_S3_READ_KEY_ID" \
        AWS_SECRET_ACCESS_KEY="$BACKUP_S3_READ_APP_KEY" \
        AWS_REGION="$BACKUP_S3_REGION" AWS_EC2_METADATA_DISABLED=true \
        aws --endpoint-url "$BACKUP_S3_ENDPOINT_URL" s3 cp \
        "s3://$BACKUP_S3_BUCKET/$KEY" "$WORK/readback-$NAME" --only-show-errors
      cmp "$FILE" "$WORK/readback-$NAME"
    done

The command pattern assumes the AWS CLI and selected external provider are compatible with the configured S3 endpoint. Review endpoint signing, bucket versioning, object lock, and lifecycle behavior against that provider before use. The ephemeral workspace contains plaintext evidence objects during collection, so it must be short-lived, access-controlled, and removed on exit. Do not run this procedure against real customer evidence until the privacy/security owner has approved the runner and destination controls.

## Restore drill

Perform a restore only into a newly created, isolated staging database and an empty private test bucket in the approved backup environment. Never test restore over the live staging database or bucket.

1. Download the selected encrypted database and evidence archives, verify their recorded SHA-256 checksums, and decrypt locally using the offline age identity.
2. Inspect the database archive with pg_restore --list. For example, after downloading the encrypted archive:
   
       age -d -i "$AGE_IDENTITY_FILE" "$DB_ARCHIVE" |
         pg_restore --exit-on-error --single-transaction --no-owner --no-privileges --dbname="$RESTORE_DATABASE_URL" -

   Restore only into the newly created empty database. Do not use --clean or --if-exists.
3. Extract the evidence archive into a temporary directory, validate every file against the included SHA-256 manifest, and upload those objects to the empty private restore bucket. Preserve the original object keys and content-type metadata required by the application. For example:

       mkdir -p "$RESTORE_WORK"
       age -d -i "$AGE_IDENTITY_FILE" "$EVIDENCE_ARCHIVE" |
         tar -xz -C "$RESTORE_WORK"
       (cd "$RESTORE_WORK/evidence" && sha256sum -c ../evidence.SHA256SUMS)

   Then upload the verified evidence directory to the empty private restore bucket using the restore destination credentials.
4. Point a separate, temporary staging app instance at the restored database and restore bucket. Verify application startup, schema/table counts, row counts, case-to-evidence references, owner-only evidence access, download byte equality, and byte-range responses.
5. Record restore start/end times, measured RTO, backup age at restore (measured RPO), missing/corrupt objects, and any manual repair. Remove the temporary database, app, and bucket contents only after recording the results and confirming they are not needed for investigation.

The job is not production-ready until both the database and object-store restore have passed independently, then together through the application.

## Pre-enable checklist

- [ ] Backblaze B2 region selected outside Neon Singapore; free 10 GB allowance confirmed; budget and retention approved.
- [ ] Backblaze B2 account created (signup states no credit card is required) and a private bucket created with encryption, versioning, and retention controls.
- [ ] Separate Neon backup key created with read/list only; destination key restricted to the dedicated bucket.
- [ ] Age recipient and offline private identity generated and securely escrowed.
- [ ] Protected GitHub Environment and secrets configured; reviewer gate enabled.
- [ ] Backup workflow reviewed for pinned dependencies, strict staging target checks, no log leakage, and cleanup.
- [ ] First encrypted backup uploaded and read-back checksum verified.
- [ ] Database archive restore passed in an empty isolated database.
- [ ] Evidence-object restore passed with manifest verification.
- [ ] Combined app restore passed; RPO/RTO recorded.

Until each item is complete, report off-site backup as not configured. Neon branch/PITR safeguards and the live evidence round-trip test are useful, but they do not replace an independent backup and restore drill.
