# ShopVoice voice-to-case integration

## Status

The voice confirmation gate is connected to the existing BolKeResolve intake flow on the research branch. It is **not deployed to the production site**, and it does not send payment, refund, order-change or merchant-support actions.

## End-to-end flow

1. The browser records speech and calls `POST /api/voice/transcribe`.
2. After successful speech-to-text, the server issues a random, one-time transcription attestation bound to the exact scrubbed transcript and the signed-in account or anonymous browser session. The browser receives the opaque token; the raw token is never stored.
3. The transcript is shown for review and rule-based extraction suggests candidate case fields. The Prisma v3.0 request uses `format=transcribe`, which returns numbers in digit-oriented form for case amount and reference extraction.
4. For an unambiguous rupee amount, an explicitly labelled order ID, or an explicitly labelled transaction / UTR / UPI reference, the browser calls `POST /api/voice/confirmation/prepare` and supplies the attestation.
5. The backend validates the unconsumed attestation and creates short-lived confirmation sessions (120 seconds) bound to the owner and exact transcript.
6. Each candidate is read back. The user must tap **Yes, this is correct** for every candidate. A rejection cancels the flow.
7. After all fields are confirmed, the server issues a one-time read-back token.
8. The browser submits the case through `POST /api/cases` with the transcription attestation and, when numeric read-back is required, the read-back token. The backend verifies ownership, transcript, amount consistency, expiry, every receipt and single use before saving.
9. A changed transcript, changed amount, missing/expired/reused token, rejected slot or replayed token is rejected with HTTP 409. When the user edits the transcript, the UI switches to typed input and asks the server to revoke the old attestation. Revocation is accepted only when the new transcript differs from the original; an unchanged machine transcript cannot be relabelled as typed input to bypass read-back.

## Example simulated interaction

Transcript:

> I used Zomato and did not get my ₹850 refund back. My order number 482719 is affected.

Expected read-back prompts:
- I heard reported case amount of ₹850.00 (INR). Is that correct?
- I heard order ID 4 8 2 7 1 9. Is that correct?

After the user confirms both:
- BolKeResolve allows the case to be saved with the matching ₹850 amount.
- The one-time token is consumed.
- Reusing the token to create another voice case is rejected.
- Changing the transcript or amount after confirmation is rejected.

The automated end-to-end test exercises this same service/API flow using a supplied transcript. It starts after speech-to-text; it does not call the paid Gnani provider or simulate a microphone recording.

## Safety boundaries

- The read-back is a user confirmation of what the transcript contains. It is **not** a bank, merchant, payment-network or order-system verification.
- OTPs, UPI PINs, passwords and security codes are excluded from read-back. They must not be spoken back or logged.
- The current matcher only read-backs explicitly labelled order IDs and transaction/reference IDs. It deliberately does not guess that arbitrary nearby digits are an ID.
- Ambiguous multiple monetary amounts are not silently selected. The user must clarify the story.
- A case amount read-back only permits saving a report. It does not authorize a payment or refund.
- No payment provider or order mutation is called by this integration.

## Deployment caveats

- Flow, receipt and attestation state is stored as authenticated Fernet ciphertext in the same primary `bolkeresolve.sqlite3` database as cases. Expired rows are purged during use. The tables store token hashes, owner hashes and ciphertext—not raw transcript text, candidate values, owner IDs or bearer tokens.
- Case creation, confirmation consumption and attestation consumption share one SQLite transaction. The transaction uses `BEGIN IMMEDIATE`; if the case insert or later database work fails, both proofs roll back and remain usable for a retry. A concurrency/rollback regression test covers this.
- Anonymous browsers receive a random, 30-day, HttpOnly, SameSite=Lax guest cookie. Voice attestations and read-back flows bind to that cookie, rather than grouping unrelated users by shared IP address or user-agent. Signed-in users bind to their account ID.
- SQLite supports multiple application workers sharing the same persistent local volume on one host. It is not a distributed database: multi-host, serverless or network-filesystem deployment still requires a shared transactional store with atomic consume semantics.
- The data directory and encryption key are resolved lazily after the app loads its `.env` configuration. Local development can create a private stable key file named `.voice-confirmation.key` in `BOLKE_DATA_DIR`. Production must provide the same stable Fernet key to every worker through `BOLKE_VOICE_CONFIRMATION_ENCRYPTION_KEY`; do not rotate or lose it while unexpired state exists. Health/config report voice as ready only when both the speech provider and encrypted confirmation storage are configured.
- The server now issues a one-time transcription attestation only after receiving and successfully transcribing uploaded audio. `POST /api/voice/confirmation/prepare` and `POST /api/cases` validate the proof against the exact transcript and the same owner. The case-save route also searches for a pending attestation matching the exact transcript, so setting `voice_input=false` or omitting the flag cannot bypass read-back. The client-side `voice_input` flag by itself is not trusted.
- If the user edits the transcript in the browser, the UI switches the case to typed input and revokes the original unused attestation. The discard endpoint requires a changed transcript and owner match; it refuses to revoke a proof when the submitted text is still identical to the ASR transcript.
- The client disables the recording control until the server reports speech provider readiness, encrypted storage readiness and permission for the current visitor. In production with mandatory authentication, an anonymous visitor cannot be shown voice-ready unless public voice is explicitly enabled.
- The explicit yes buttons are real browser interaction. A Chromium test uses a fake microphone and a test-only STT adapter enabled only when `BOLKE_ENV=test`; no real audio or paid provider is involved in CI. This is not a deployed production-domain test.
- The ASR transcript and extracted fields remain suggestions; users must review them.

## Tests

The dedicated confirmation workflow runs:
- Policy tests for read-back, OTP handling, payment UI approval, retries, audit redaction and one-time receipts.
- API tests for case save, transcript tampering, rejected confirmation, OTP exclusion, typed intake, missing/expired/replayed provenance and frontend wiring.
- Persistence/concurrency tests that complete a read-back from a second service instance, race one-time attestation consumption, verify late-loaded environment paths and prove that rolling back a case transaction restores both one-time proofs.
- API tests for distinct anonymous-browser ownership, HttpOnly guest-cookie attributes, save rollback, account-aware readiness and safe edited-transcript attestation revocation.
- A real Chromium browser test using a fake microphone, the test-only STT adapter, read-back button clicks and the case-save UI.
- `node --check frontend/app.js`, plus extraction and resolution API regression tests.