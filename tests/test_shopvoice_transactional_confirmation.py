import sys
import unittest
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parents[1] / "research" / "shopvoice-lab"
sys.path.insert(0, str(MODULE_DIR))

from transactional_confirmation import (
    GateStatus,
    SlotType,
    TransactionalConfirmationGate,
)


class TransactionalConfirmationGateTests(unittest.TestCase):
    def setUp(self):
        self.gate = TransactionalConfirmationGate()

    def test_order_id_needs_explicit_confirmation_and_one_time_receipt(self):
        result = self.gate.prepare(SlotType.ORDER_ID, "482 719")
        self.assertEqual(result.status, GateStatus.CONFIRMATION_REQUIRED)
        self.assertIn("4 8 2 7 1 9", result.prompt)
        self.assertFalse(self.gate.consume_for_action(result.session, result.receipt))

        confirmed = self.gate.record_response(result.session, "yes")
        self.assertEqual(confirmed.status, GateStatus.CONFIRMED)
        self.assertTrue(self.gate.consume_for_action(result.session, confirmed.receipt))
        self.assertFalse(self.gate.consume_for_action(result.session, confirmed.receipt))

    def test_uncalibrated_confidence_never_bypasses_confirmation(self):
        result = self.gate.prepare(
            SlotType.ORDER_ID, "482719",
            confidence=0.99, confidence_is_calibrated=False
        )
        self.assertEqual(result.status, GateStatus.CONFIRMATION_REQUIRED)
        self.assertIn("UNCALIBRATED", result.reason_code)

    def test_low_calibrated_confidence_requires_recapture(self):
        result = self.gate.prepare(
            SlotType.ORDER_ID, "482719",
            confidence=0.35, confidence_is_calibrated=True
        )
        self.assertEqual(result.status, GateStatus.RECAPTURE_REQUIRED)
        self.assertIsNone(result.receipt)
        retry = self.gate.recapture(
            result.session, "482719", confidence=0.97, confidence_is_calibrated=True
        )
        self.assertEqual(retry.status, GateStatus.CONFIRMATION_REQUIRED)

    def test_rejection_never_authorizes_and_requires_recapture(self):
        result = self.gate.prepare(SlotType.ORDER_ID, "482719")
        rejected = self.gate.record_response(result.session, "no")
        self.assertEqual(rejected.status, GateStatus.RECAPTURE_REQUIRED)
        self.assertFalse(self.gate.consume_for_action(result.session, rejected.receipt))
        retry = self.gate.recapture(result.session, "482718")
        self.assertEqual(retry.status, GateStatus.CONFIRMATION_REQUIRED)
        self.assertIn("4 8 2 7 1 8", retry.prompt)

    def test_ambiguous_response_does_not_confirm(self):
        result = self.gate.prepare(SlotType.ORDER_ID, "482719")
        ambiguous = self.gate.record_response(result.session, "yes, but maybe")
        self.assertEqual(ambiguous.status, GateStatus.CONFIRMATION_REQUIRED)
        self.assertIsNone(ambiguous.receipt)

    def test_payment_requires_recipient_and_confirms_full_amount_and_payee(self):
        blocked = self.gate.prepare(SlotType.PAYMENT_AMOUNT, "2499")
        self.assertEqual(blocked.status, GateStatus.BLOCKED_CONTEXT)
        self.assertIsNone(blocked.session)
        missing_currency = self.gate.prepare(
            SlotType.PAYMENT_AMOUNT, "2499", context={"payee": "ACME Stores"}
        )
        self.assertEqual(missing_currency.status, GateStatus.BLOCKED_CONTEXT)

        result = self.gate.prepare(
            SlotType.PAYMENT_AMOUNT, "2,499",
            context={"payee": "ACME Stores", "currency": "INR"}
        )
        self.assertEqual(result.status, GateStatus.CONFIRMATION_REQUIRED)
        self.assertIn("₹2,499.00 (INR) to ACME Stores", result.prompt)
        spoken_yes = self.gate.record_response(result.session, "haan")
        self.assertEqual(spoken_yes.status, GateStatus.CONFIRMATION_REQUIRED)
        self.assertEqual(spoken_yes.reason_code, "PAYMENT_REQUIRES_IN_APP_CONFIRMATION")
        confirmed = self.gate.record_response(result.session, "yes", channel="ui")
        self.assertEqual(confirmed.status, GateStatus.CONFIRMED)

    def test_phone_prompt_masks_all_but_last_four_digits(self):
        result = self.gate.prepare(SlotType.PHONE_NUMBER, "9876543210")
        self.assertIn("3 2 1 0", result.prompt)
        self.assertNotIn("9876543210", result.prompt)

    def test_otp_is_never_spoken_or_stored(self):
        secret = "472916"
        result = self.gate.prepare(SlotType.OTP, secret)
        self.assertEqual(result.status, GateStatus.SECURE_ENTRY_REQUIRED)
        self.assertIsNone(result.session)
        self.assertNotIn(secret, result.prompt)
        self.assertNotIn(secret, str(result.audit_record))
        self.assertNotIn(secret, repr(result))

    def test_invalid_identifier_requires_recapture(self):
        result = self.gate.prepare(SlotType.ORDER_ID, "AB-123")
        self.assertEqual(result.status, GateStatus.RECAPTURE_REQUIRED)
        self.assertEqual(result.reason_code, "EXPECTED_DIGITS")

    def test_payment_receipt_cannot_be_used_for_another_session(self):
        first = self.gate.prepare(
            SlotType.PAYMENT_AMOUNT, "1499", context={"payee": "Store A", "currency": "INR"}
        )
        second = self.gate.prepare(
            SlotType.PAYMENT_AMOUNT, "1499", context={"payee": "Store B", "currency": "INR"}
        )
        confirmed = self.gate.record_response(first.session, "yes", channel="ui")
        self.assertFalse(self.gate.consume_for_action(second.session, confirmed.receipt))

    def test_handoff_after_maximum_repeated_rejections(self):
        result = self.gate.prepare(SlotType.ORDER_ID, "482719")
        for _ in range(3):
            self.assertEqual(result.status, GateStatus.CONFIRMATION_REQUIRED)
            result = self.gate.record_response(result.session, "no")
            if result.status == GateStatus.RECAPTURE_REQUIRED:
                result = self.gate.recapture(result.session, "482719")
        self.assertEqual(result.status, GateStatus.HANDOFF_REQUIRED)
        self.assertFalse(self.gate.consume_for_action(result.session, result.receipt))


    def test_receipt_is_bound_to_confirmed_payee_context(self):
        result = self.gate.prepare(
            SlotType.PAYMENT_AMOUNT, "2499",
            context={"payee": "Store A", "currency": "INR"}
        )
        confirmed = self.gate.record_response(result.session, "yes", channel="ui")
        result.session.context["payee"] = "Store B"
        self.assertFalse(self.gate.consume_for_action(result.session, confirmed.receipt))

    def test_expired_receipt_cannot_authorize(self):
        from dataclasses import replace
        result = self.gate.prepare(SlotType.ORDER_ID, "482719")
        confirmed = self.gate.record_response(result.session, "yes")
        expired = replace(confirmed.receipt, expires_at_utc="2000-01-01T00:00:00+00:00")
        self.assertFalse(self.gate.consume_for_action(result.session, expired))

    def test_audit_record_never_contains_raw_candidate(self):
        candidate = "928374651020"
        result = self.gate.prepare(SlotType.TRANSACTION_ID, candidate)
        self.assertNotIn(candidate, str(result.audit_record))
        self.assertNotIn(candidate, repr(result.session))


if __name__ == "__main__":
    unittest.main()
