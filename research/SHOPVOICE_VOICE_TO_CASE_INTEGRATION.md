# ShopVoice voice-to-case integration

## Status

The voice confirmation gate is connected to the existing BolKeResolve intake flow on the research branch. It is **not deployed to the production site**, and it does not send payment, refund, order-change or merchant-support actions.

## End-to-end flow

1. The browser records speech and calls the existing `/api/voice/transcribe` endpoint.
2. The transcript is shown for review and the existing rule-based extraction fills candidate case fields.
3. For an unambiguous rupee amount, an explicitly labelled order ID, or an explicitly labelled transaction / UTR / UPI reference, the browser calls `POST /api/voice/confirmation/prepare`.
4. The backend creates short-lived confirmation sessions (120 seconds) bound to the signed-in account or guest session and the exact transcript.
5. Each candidate is read back. The user must tap **Yes, this is correct** for every candidate. A rejection cancels the flow; an edited transcript starts a fresh flow.
6. After all fields are confirmed, the server issues a one-time token.
7. The browser submits the case through the existing `POST /api/cases` route with `voice_input=true` and the token. The route verifies ownership, exact transcript, amount consistency, expiry, every receipt and single use before saving.
8. A changed transcript, changed amount, missing/expired token, rejected slot or replayed token is rejected with HTTP 409.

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

- Confirmation flow state is currently held in process memory for at most 120 seconds. Missing state fails closed. This prototype therefore requires a single process and is not yet suitable for multi-worker, serverless or horizontally scaled production deployment.
- Before production, move flow/session state to a shared encrypted TTL store, with atomic token consumption and account/session binding across workers.
- The UI's `voice_input` marker is client-supplied. A production-grade provenance boundary should bind a server-issued transcription attestation to the case save request so clients cannot deliberately mislabel a voice transcript as typed input.
- The explicit yes buttons are real browser interaction, but no deployed UI test has been run against the production domain.
- The ASR transcript and extracted fields remain suggestions; users must review them.

## Tests

The dedicated confirmation workflow runs:
- 14 policy tests for read-back, OTP handling, payment UI approval, retries, audit redaction and one-time receipts.
- 7 end-to-end tests for case save, transcript tampering, rejected confirmation, OTP exclusion, typed intake and frontend wiring.
- `node --check frontend/app.js`.

Additional extraction and resolution regression tests are included in the workflow.