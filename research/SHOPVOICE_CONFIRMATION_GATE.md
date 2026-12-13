# ShopVoice transactional confirmation gate

## What it protects

The research module research/shopvoice-lab/transactional_confirmation.py provides a fail-closed gate for speech-extracted order IDs, transaction IDs, phone numbers, PIN codes, account numbers, product codes, quantities, payment amounts and refund amounts.

It is intentionally not wired to the production BolKeResolve backend or a payment provider. It defines a safe policy boundary that an application integration can call.

## Policy

1. Never execute an order mutation, payment or refund based on an unconfirmed ASR candidate.
2. Always ask for explicit yes/no confirmation for high-impact values, even where a future confidence score is high.
3. Whisper generation scores are not automatically treated as calibrated confidence. An uncalibrated score cannot bypass the confirmation gate.
4. If a properly calibrated confidence signal falls below the configured threshold (0.75 by default), request a fresh capture before read-back.
5. Read long IDs digit by digit. Mask phone and account numbers to their last four digits in spoken prompts.
6. A payment amount cannot be confirmed without identifying the payee. The confirmation prompt includes both amount and payee.
7. An exact affirmative response is required. Negative or ambiguous answers never authorize an action.
8. After repeated failure, hand the case to a human agent.
9. OTP values must be entered in a secure verification field. This module does not normalize, speak, fingerprint, retain, or audit the OTP candidate.
10. Audit records contain a process-keyed HMAC fingerprint and state metadata, never raw field values or user responses.

## Integration contract

- Call prepare() after the speech pipeline has produced a candidate field.
- If it returns RECAPTURE_REQUIRED, re-record the relevant field.
- If it returns CONFIRMATION_REQUIRED, present the returned read-back prompt and pass the user's response to record_response().
- For order IDs and other non-payment fields, an explicit spoken yes/no may complete the read-back.
- For payment/refund amounts, a spoken yes only records verbal acknowledgement; call record_response(session, 'yes', channel='ui') only from the app's explicit confirmation control.
- Only after CONFIRMED, call consume_for_action(session, receipt) immediately before the caller's own action. It returns true once; the receipt expires after 120 seconds and is bound to the exact candidate and context.
- SECURE_ENTRY_REQUIRED must route the user to a secure OTP entry field and must not be handled as an ordinary speech slot.
- HANDOFF_REQUIRED must stop automation and route to a human.

The gate itself never sends a payment, edits an order, issues a refund or stores a database record.

## Running tests

Run:
    python -m unittest discover -s tests -p "test_shopvoice_transactional_confirmation.py" -v

A dedicated GitHub Actions workflow runs these tests on this research branch.

## Demo example

    gate = TransactionalConfirmationGate()
    pending = gate.prepare(
        "payment_amount",
        "2499",
        context={"currency": "INR", "payee": "ACME Stores"},
    )
    # Show pending.prompt to the user; do not call a payment API yet.
    # Speech alone is not sufficient for payment authorization.
    heard_yes = gate.record_response(pending.session, "yes")
    confirmed = gate.record_response(pending.session, "yes", channel="ui")
    if confirmed.status == GateStatus.CONFIRMED:
        if gate.consume_for_action(pending.session, confirmed.receipt):
            # Only now may the app invoke its own separately validated action.
            pass

## Known limits

- This is a policy gate, not a calibrated ASR confidence model. The current Whisper inference path does not provide a confidence signal that should be trusted as a probability.
- The affirmative/negative response parser uses a small exact phrase allowlist. Production should use explicit UI controls or a validated confirmation classifier; open-ended language must not be interpreted as consent.
- The UI confirmation control must be a real, authenticated user interaction in the product. This research module does not implement or render that control.
- This prototype keeps session candidates in process memory until the session is cleared. Production should use short-lived encrypted state, strict access controls and deletion on completion or timeout.
- HMAC fingerprints are for privacy-preserving correlation within one process; they are not an audit database or proof of user identity.
- Confirmation only guards the field it receives. Real payment authorization must separately verify amount, currency, recipient, account state, idempotency and payment-provider result.
- Never use successful ASR as a substitute for user consent or payment-provider authorization.
