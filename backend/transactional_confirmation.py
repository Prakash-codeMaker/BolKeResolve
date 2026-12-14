"""Fail-closed confirmation policy for high-impact speech-extracted commerce fields.

This is an isolated research module. It does not execute payments, refunds,
order mutations, or authentication. Callers must consume a one-time receipt
immediately before invoking their own downstream action.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any, Mapping


class SlotType(str, Enum):
    ORDER_ID = "order_id"
    TRANSACTION_ID = "transaction_id"
    PHONE_NUMBER = "phone_number"
    PIN_CODE = "pin_code"
    ACCOUNT_NUMBER = "account_number"
    PRODUCT_CODE = "product_code"
    QUANTITY = "quantity"
    PAYMENT_AMOUNT = "payment_amount"
    CASE_AMOUNT = "case_amount"
    REFUND_AMOUNT = "refund_amount"
    OTP = "otp"


class GateStatus(str, Enum):
    CONFIRMATION_REQUIRED = "confirmation_required"
    RECAPTURE_REQUIRED = "recapture_required"
    SECURE_ENTRY_REQUIRED = "secure_entry_required"
    CONFIRMED = "confirmed"
    HANDOFF_REQUIRED = "handoff_required"
    BLOCKED_CONTEXT = "blocked_context"
    INVALID_STATE = "invalid_state"


@dataclass
class ConfirmationSession:
    session_id: str
    slot_type: SlotType
    candidate_value: str = field(repr=False)
    candidate_fingerprint: str
    context: dict[str, str] = field(default_factory=dict, repr=False)
    status: GateStatus = GateStatus.CONFIRMATION_REQUIRED
    attempt: int = 1
    reason_code: str = "EXPLICIT_CONFIRMATION_REQUIRED"


@dataclass(frozen=True)
class ConfirmationReceipt:
    session_id: str
    slot_type: str
    candidate_fingerprint: str
    issued_at_utc: str
    expires_at_utc: str


@dataclass
class GateResult:
    status: GateStatus
    prompt: str
    reason_code: str
    session: ConfirmationSession | None = None
    receipt: ConfirmationReceipt | None = None
    audit_record: dict[str, Any] = field(default_factory=dict)


class TransactionalConfirmationGate:
    """In-memory, fail-closed confirmation gate for risky commerce values."""

    AFFIRMATIVE = {
        "yes", "yes correct", "that is correct", "that's correct",
        "haan", "han", "ha", "haan ji", "ji haan", "sahi hai",
        "bilkul sahi",
    }
    NEGATIVE = {
        "no", "no that is wrong", "that's wrong", "not correct",
        "nahi", "nahin", "nahee", "galat hai", "sahi nahi hai",
    }

    def __init__(self, *, minimum_calibrated_confidence: float = 0.75, max_attempts: int = 3, receipt_ttl_seconds: int = 120):
        if not 0.0 <= minimum_calibrated_confidence <= 1.0:
            raise ValueError("minimum_calibrated_confidence must be between 0 and 1")
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if receipt_ttl_seconds < 1:
            raise ValueError("receipt_ttl_seconds must be at least 1")
        self.minimum_calibrated_confidence = minimum_calibrated_confidence
        self.max_attempts = max_attempts
        self.receipt_ttl_seconds = receipt_ttl_seconds
        self._audit_key = secrets.token_bytes(32)
        self._consumed_receipts: set[str] = set()

    @staticmethod
    def _utc_now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def _fingerprint(self, slot_type: SlotType, value: str, context: Mapping[str, str] | None = None) -> str:
        payload = json.dumps(
            {"slot_type": slot_type.value, "value": value, "context": dict(sorted((context or {}).items()))},
            ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")
        return hmac.new(self._audit_key, payload, hashlib.sha256).hexdigest()

    @staticmethod
    def _normalise_yes_no(response: str) -> str:
        text = str(response).strip().lower()
        text = re.sub(r"[.!?,;:]+", " ", text)
        return " ".join(text.split())

    @staticmethod
    def _canonicalise(slot_type: SlotType, value: str) -> str:
        raw = str(value).strip()
        if slot_type in {
            SlotType.ORDER_ID,
            SlotType.TRANSACTION_ID,
            SlotType.PHONE_NUMBER,
            SlotType.PIN_CODE,
            SlotType.ACCOUNT_NUMBER,
        }:
            digits = re.sub(r"[\s-]", "", raw)
            if not digits.isdigit():
                raise ValueError("EXPECTED_DIGITS")
            lengths = {
                SlotType.ORDER_ID: (4, 32),
                SlotType.TRANSACTION_ID: (6, 40),
                SlotType.PHONE_NUMBER: (10, 15),
                SlotType.PIN_CODE: (5, 8),
                SlotType.ACCOUNT_NUMBER: (4, 24),
            }
            low, high = lengths[slot_type]
            if not low <= len(digits) <= high:
                raise ValueError("INVALID_DIGIT_LENGTH")
            return digits

        if slot_type == SlotType.PRODUCT_CODE:
            code = re.sub(r"\s+", "", raw).upper()
            if not 2 <= len(code) <= 32 or not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]*", code):
                raise ValueError("INVALID_PRODUCT_CODE")
            return code

        if slot_type == SlotType.QUANTITY:
            if not re.fullmatch(r"\d{1,4}", raw):
                raise ValueError("INVALID_QUANTITY")
            quantity = int(raw)
            if quantity < 1:
                raise ValueError("INVALID_QUANTITY")
            return str(quantity)

        if slot_type in {SlotType.PAYMENT_AMOUNT, SlotType.REFUND_AMOUNT, SlotType.CASE_AMOUNT}:
            try:
                amount = Decimal(raw.replace(",", "").replace("₹", "").strip())
            except InvalidOperation as exc:
                raise ValueError("INVALID_AMOUNT") from exc
            if not amount.is_finite() or amount <= 0 or amount > Decimal("1000000000"):
                raise ValueError("INVALID_AMOUNT")
            return format(amount.quantize(Decimal("0.01")), "f")

        if slot_type == SlotType.OTP:
            raise ValueError("OTP_MUST_USE_SECURE_ENTRY")

        raise ValueError("UNSUPPORTED_SLOT_TYPE")

    @staticmethod
    def _masked_spoken_value(slot_type: SlotType, value: str) -> str:
        if slot_type == SlotType.PHONE_NUMBER:
            return f"the phone number ending in {' '.join(value[-4:])}"
        if slot_type == SlotType.ACCOUNT_NUMBER:
            return f"the account ending in {' '.join(value[-4:])}"
        if slot_type in {SlotType.ORDER_ID, SlotType.TRANSACTION_ID, SlotType.PIN_CODE}:
            return " ".join(value)
        if slot_type in {SlotType.PAYMENT_AMOUNT, SlotType.REFUND_AMOUNT, SlotType.CASE_AMOUNT}:
            amount = Decimal(value)
            return f"{amount:,.2f}"
        if slot_type == SlotType.QUANTITY:
            return str(value)
        return value

    def _prompt(self, slot_type: SlotType, value: str, context: Mapping[str, str]) -> str:
        spoken = self._masked_spoken_value(slot_type, value)
        if slot_type == SlotType.ORDER_ID:
            subject = f"order ID {spoken}"
        elif slot_type == SlotType.TRANSACTION_ID:
            subject = f"transaction ID {spoken}"
        elif slot_type == SlotType.PHONE_NUMBER:
            subject = spoken
        elif slot_type == SlotType.PIN_CODE:
            subject = f"PIN code {spoken}"
        elif slot_type == SlotType.ACCOUNT_NUMBER:
            subject = spoken
        elif slot_type == SlotType.PRODUCT_CODE:
            subject = f"product code {spoken}"
        elif slot_type == SlotType.QUANTITY:
            subject = f"quantity {spoken}"
        elif slot_type == SlotType.PAYMENT_AMOUNT:
            currency = context["currency"].upper()
            symbol = {"INR": "₹", "USD": "US$", "EUR": "€", "GBP": "£"}.get(currency, currency + " ")
            subject = f"payment of {symbol}{spoken} ({currency}) to {context['payee']}"
        elif slot_type == SlotType.REFUND_AMOUNT:
            currency = context.get("currency", "INR").upper()
            symbol = {"INR": "₹", "USD": "US$", "EUR": "€", "GBP": "£"}.get(currency, currency + " ")
            subject = f"refund amount of {symbol}{spoken} ({currency})"
        elif slot_type == SlotType.CASE_AMOUNT:
            subject = f"reported case amount of ₹{spoken} (INR)"
        else:
            raise ValueError("OTP cannot be spoken")
        return (
            f"I heard {subject}. Is that correct? "
            "Please say only yes or no. I will not continue until you confirm."
        )

    def _audit(
        self, *, session_id: str | None, slot_type: SlotType, status: GateStatus,
        attempt: int, fingerprint: str | None, reason_code: str,
    ) -> dict[str, Any]:
        # Never put raw values, user responses, OTPs, or full phone/account
        # numbers into audit records.
        return {
            "session_id": session_id,
            "slot_type": slot_type.value,
            "status": status.value,
            "attempt": attempt,
            "candidate_fingerprint": fingerprint,
            "reason_code": reason_code,
            "timestamp_utc": self._utc_now(),
        }

    def prepare(
        self, slot_type: SlotType | str, candidate_value: str | None, *,
        confidence: float | None = None, confidence_is_calibrated: bool = False,
        context: Mapping[str, str] | None = None,
    ) -> GateResult:
        slot = SlotType(slot_type)

        # OTPs never pass through read-back, fingerprints, or session storage.
        if slot == SlotType.OTP:
            return GateResult(
                status=GateStatus.SECURE_ENTRY_REQUIRED,
                prompt=(
                    "For security, enter the one-time code in the secure verification field. "
                    "I will not read it aloud, retain it in this session, or write it to logs."
                ),
                reason_code="OTP_SECURE_ENTRY_ONLY",
                audit_record=self._audit(
                    session_id=None, slot_type=slot, status=GateStatus.SECURE_ENTRY_REQUIRED,
                    attempt=1, fingerprint=None, reason_code="OTP_SECURE_ENTRY_ONLY",
                ),
            )

        try:
            value = self._canonicalise(slot, candidate_value or "")
        except ValueError as exc:
            code = str(exc)
            return GateResult(
                status=GateStatus.RECAPTURE_REQUIRED,
                prompt="I could not safely understand that value. Please say it again slowly.",
                reason_code=code,
                audit_record=self._audit(
                    session_id=None, slot_type=slot, status=GateStatus.RECAPTURE_REQUIRED,
                    attempt=1, fingerprint=None, reason_code=code,
                ),
            )

        safe_context = {str(k): str(v).strip() for k, v in (context or {}).items()}
        if slot == SlotType.PAYMENT_AMOUNT and (
            not safe_context.get("payee")
            or not safe_context.get("currency")
            or not re.fullmatch(r"[A-Z]{3}", safe_context.get("currency", "").upper())
        ):
            return GateResult(
                status=GateStatus.BLOCKED_CONTEXT,
                prompt="I need the payment recipient and a valid three-letter currency code before confirmation.",
                reason_code="PAYMENT_RECIPIENT_AND_CURRENCY_REQUIRED",
                audit_record=self._audit(
                    session_id=None, slot_type=slot, status=GateStatus.BLOCKED_CONTEXT,
                    attempt=1, fingerprint=None, reason_code="PAYMENT_RECIPIENT_REQUIRED",
                ),
            )

        session_id = str(uuid.uuid4())
        fingerprint = self._fingerprint(slot, value, safe_context)
        session = ConfirmationSession(
            session_id=session_id,
            slot_type=slot,
            candidate_value=value,
            candidate_fingerprint=fingerprint,
            context=safe_context,
        )

        reason = "EXPLICIT_CONFIRMATION_REQUIRED"
        if confidence is not None and confidence_is_calibrated:
            if not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
                session.status = GateStatus.RECAPTURE_REQUIRED
                session.reason_code = "INVALID_CONFIDENCE_VALUE"
                return GateResult(
                    status=session.status,
                    prompt="I am not confident enough in that value. Please say it again slowly.",
                    reason_code=session.reason_code,
                    session=session,
                    audit_record=self._audit(
                        session_id=session_id, slot_type=slot, status=session.status,
                        attempt=1, fingerprint=fingerprint, reason_code=session.reason_code,
                    ),
                )
            if confidence < self.minimum_calibrated_confidence:
                session.status = GateStatus.RECAPTURE_REQUIRED
                session.reason_code = "LOW_CALIBRATED_CONFIDENCE"
                return GateResult(
                    status=session.status,
                    prompt="I am not confident enough in that value. Please say it again slowly.",
                    reason_code=session.reason_code,
                    session=session,
                    audit_record=self._audit(
                        session_id=session_id, slot_type=slot, status=session.status,
                        attempt=1, fingerprint=fingerprint, reason_code=session.reason_code,
                    ),
                )
        elif confidence is not None:
            reason = "UNCALIBRATED_CONFIDENCE_IGNORED_CONFIRMATION_REQUIRED"
        else:
            reason = "NO_CONFIDENCE_SIGNAL_CONFIRMATION_REQUIRED"

        session.status = GateStatus.CONFIRMATION_REQUIRED
        session.reason_code = reason
        return GateResult(
            status=session.status,
            prompt=self._prompt(slot, value, safe_context),
            reason_code=reason,
            session=session,
            audit_record=self._audit(
                session_id=session_id, slot_type=slot, status=session.status,
                attempt=1, fingerprint=fingerprint, reason_code=reason,
            ),
        )

    def record_response(self, session: ConfirmationSession, response: str, *, channel: str = "speech") -> GateResult:
        if session.status != GateStatus.CONFIRMATION_REQUIRED:
            return self._invalid_state(session, "SESSION_NOT_AWAITING_CONFIRMATION")

        # Exact allowlist only. The raw response is never saved.
        answer = self._normalise_yes_no(response)
        if answer in self.AFFIRMATIVE:
            if session.slot_type in {SlotType.PAYMENT_AMOUNT, SlotType.REFUND_AMOUNT} and channel not in {"ui", "secure_ui"}:
                return GateResult(
                    status=GateStatus.CONFIRMATION_REQUIRED,
                    prompt="I heard your verbal confirmation. To protect this transaction, please tap Confirm in the app.",
                    reason_code="PAYMENT_REQUIRES_IN_APP_CONFIRMATION",
                    session=session,
                    audit_record=self._audit(
                        session_id=session.session_id, slot_type=session.slot_type,
                        status=session.status, attempt=session.attempt,
                        fingerprint=session.candidate_fingerprint,
                        reason_code="PAYMENT_REQUIRES_IN_APP_CONFIRMATION",
                    ),
                )
            if channel not in {"speech", "ui", "secure_ui"}:
                return GateResult(
                    status=GateStatus.CONFIRMATION_REQUIRED,
                    prompt="Please confirm using the app's explicit confirmation control.",
                    reason_code="UNSUPPORTED_CONFIRMATION_CHANNEL",
                    session=session,
                )
            session.status = GateStatus.CONFIRMED
            session.reason_code = "USER_EXPLICITLY_CONFIRMED"
            issued_at = datetime.now(timezone.utc)
            receipt = ConfirmationReceipt(
                session_id=session.session_id,
                slot_type=session.slot_type.value,
                candidate_fingerprint=session.candidate_fingerprint,
                issued_at_utc=issued_at.isoformat(),
                expires_at_utc=(issued_at + timedelta(seconds=self.receipt_ttl_seconds)).isoformat(),
            )
            return GateResult(
                status=session.status,
                prompt="Confirmed. The caller may now consume the one-time confirmation receipt.",
                reason_code=session.reason_code,
                session=session,
                receipt=receipt,
                audit_record=self._audit(
                    session_id=session.session_id, slot_type=session.slot_type,
                    status=session.status, attempt=session.attempt,
                    fingerprint=session.candidate_fingerprint, reason_code=session.reason_code,
                ),
            )

        if answer in self.NEGATIVE:
            session.candidate_value = ""
            session.status = (
                GateStatus.HANDOFF_REQUIRED
                if session.attempt >= self.max_attempts
                else GateStatus.RECAPTURE_REQUIRED
            )
            session.reason_code = "USER_REJECTED_CANDIDATE"
            prompt = (
                "I will not use that value. Please repeat it slowly."
                if session.status == GateStatus.RECAPTURE_REQUIRED
                else "I could not safely verify that value. I will hand this to a human agent."
            )
            return GateResult(
                status=session.status, prompt=prompt, reason_code=session.reason_code,
                session=session,
                audit_record=self._audit(
                    session_id=session.session_id, slot_type=session.slot_type,
                    status=session.status, attempt=session.attempt,
                    fingerprint=session.candidate_fingerprint, reason_code=session.reason_code,
                ),
            )

        return GateResult(
            status=GateStatus.CONFIRMATION_REQUIRED,
            prompt="I did not receive a clear yes or no. Please answer only yes or no.",
            reason_code="AMBIGUOUS_CONFIRMATION_RESPONSE",
            session=session,
            audit_record=self._audit(
                session_id=session.session_id, slot_type=session.slot_type,
                status=session.status, attempt=session.attempt,
                fingerprint=session.candidate_fingerprint,
                reason_code="AMBIGUOUS_CONFIRMATION_RESPONSE",
            ),
        )

    def recapture(
        self, session: ConfirmationSession, candidate_value: str, *,
        confidence: float | None = None, confidence_is_calibrated: bool = False,
    ) -> GateResult:
        if session.status != GateStatus.RECAPTURE_REQUIRED:
            return self._invalid_state(session, "SESSION_NOT_AWAITING_RECAPTURE")
        if session.attempt >= self.max_attempts:
            session.status = GateStatus.HANDOFF_REQUIRED
            session.reason_code = "MAXIMUM_RECAPTURE_ATTEMPTS_REACHED"
            return GateResult(
                status=session.status,
                prompt="I could not safely verify that value. I will hand this to a human agent.",
                reason_code=session.reason_code,
                session=session,
                audit_record=self._audit(
                    session_id=session.session_id, slot_type=session.slot_type,
                    status=session.status, attempt=session.attempt,
                    fingerprint=session.candidate_fingerprint, reason_code=session.reason_code,
                ),
            )
        try:
            value = self._canonicalise(session.slot_type, candidate_value)
        except ValueError as exc:
            session.attempt += 1
            session.candidate_value = ""
            session.status = (
                GateStatus.HANDOFF_REQUIRED
                if session.attempt >= self.max_attempts else GateStatus.RECAPTURE_REQUIRED
            )
            session.reason_code = str(exc)
            return GateResult(
                status=session.status,
                prompt="That value still does not look valid. Please repeat it carefully.",
                reason_code=session.reason_code,
                session=session,
                audit_record=self._audit(
                    session_id=session.session_id, slot_type=session.slot_type,
                    status=session.status, attempt=session.attempt,
                    fingerprint=session.candidate_fingerprint, reason_code=session.reason_code,
                ),
            )

        session.attempt += 1
        session.candidate_value = value
        session.candidate_fingerprint = self._fingerprint(session.slot_type, value, session.context)
        if confidence is not None and confidence_is_calibrated:
            if not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0 or confidence < self.minimum_calibrated_confidence:
                session.status = (
                    GateStatus.HANDOFF_REQUIRED
                    if session.attempt >= self.max_attempts else GateStatus.RECAPTURE_REQUIRED
                )
                session.reason_code = "LOW_OR_INVALID_CALIBRATED_CONFIDENCE"
                return GateResult(
                    status=session.status,
                    prompt="That is still unclear. Please repeat it once more or ask for an agent.",
                    reason_code=session.reason_code,
                    session=session,
                    audit_record=self._audit(
                        session_id=session.session_id, slot_type=session.slot_type,
                        status=session.status, attempt=session.attempt,
                        fingerprint=session.candidate_fingerprint, reason_code=session.reason_code,
                    ),
                )

        session.status = GateStatus.CONFIRMATION_REQUIRED
        session.reason_code = "RECAPTURED_EXPLICIT_CONFIRMATION_REQUIRED"
        return GateResult(
            status=session.status,
            prompt=self._prompt(session.slot_type, value, session.context),
            reason_code=session.reason_code,
            session=session,
            audit_record=self._audit(
                session_id=session.session_id, slot_type=session.slot_type,
                status=session.status, attempt=session.attempt,
                fingerprint=session.candidate_fingerprint, reason_code=session.reason_code,
            ),
        )

    def validate_for_action(
        self, session: ConfirmationSession, receipt: ConfirmationReceipt | None,
    ) -> bool:
        """Validate a receipt without consuming it.

        Persistent callers should perform the one-time state deletion in their own
        database transaction so the receipt and the protected write commit together.
        """
        if receipt is None or session.status != GateStatus.CONFIRMED:
            return False
        if receipt.session_id != session.session_id:
            return False
        if receipt.slot_type != session.slot_type.value:
            return False
        if not hmac.compare_digest(receipt.candidate_fingerprint, session.candidate_fingerprint):
            return False
        current_fingerprint = self._fingerprint(session.slot_type, session.candidate_value, session.context)
        if not hmac.compare_digest(current_fingerprint, session.candidate_fingerprint):
            return False
        try:
            expires_at = datetime.fromisoformat(receipt.expires_at_utc)
        except (TypeError, ValueError):
            return False
        if datetime.now(timezone.utc) > expires_at:
            return False
        return True

    def consume_for_action(
        self, session: ConfirmationSession, receipt: ConfirmationReceipt | None,
    ) -> bool:
        """Consume a one-time receipt immediately before the caller's own action."""
        if not self.validate_for_action(session, receipt):
            return False
        assert receipt is not None
        if receipt.session_id in self._consumed_receipts:
            return False
        self._consumed_receipts.add(receipt.session_id)
        return True

    def _invalid_state(self, session: ConfirmationSession, reason: str) -> GateResult:
        return GateResult(
            status=GateStatus.INVALID_STATE,
            prompt="This confirmation session is no longer valid. Please start again.",
            reason_code=reason,
            session=session,
            audit_record=self._audit(
                session_id=session.session_id, slot_type=session.slot_type,
                status=GateStatus.INVALID_STATE, attempt=session.attempt,
                fingerprint=session.candidate_fingerprint, reason_code=reason,
            ),
        )
