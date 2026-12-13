"""Orchestrate transactional read-back for voice-originated case intake.

Confirmation sessions are intentionally short-lived and in-process. This keeps
raw candidate values out of database logs. In production, a multi-worker or
serverless deployment must replace this store with shared, encrypted, TTL-bound
server storage; missing state always fails closed.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from backend.extraction import extract_case_facts
from backend.transactional_confirmation import (
    ConfirmationReceipt,
    ConfirmationSession,
    GateStatus,
    SlotType,
    TransactionalConfirmationGate,
)


@dataclass
class _Flow:
    flow_id: str
    owner_id: str
    transcript_digest: str
    created_at: float
    expires_at: float
    sessions: dict[str, ConfirmationSession] = field(default_factory=dict, repr=False)
    receipts: dict[str, ConfirmationReceipt] = field(default_factory=dict, repr=False)
    confirmation_token_hash: str = ""
    ready: bool = False
    consumed: bool = False
    amount_candidate: str = field(default="", repr=False)


class VoiceCaseConfirmationService:
    """Confirm the sensitive numeric facts found in a voice case transcript."""

    FLOW_TTL_SECONDS = 120
    MAX_ACTIVE_FLOWS = 256
    MAX_NUMERIC_SLOTS = 5

    _ID_PATTERNS = (
        (
            SlotType.ORDER_ID,
            re.compile(
                r"\border\s*(?:id|number|no\.?|#)\s*(?:is|:|#)?\s*"
                r"([0-9](?:[\s-]?[0-9]){3,31})\b",
                re.IGNORECASE,
            ),
        ),
        (
            SlotType.TRANSACTION_ID,
            re.compile(
                r"\b(?:transaction\s*(?:id|number|no\.?|#)|utr(?:\s*(?:id|number|no\.?|#))?|"
                r"upi\s*(?:reference|ref)\s*(?:id|number|no\.?|#)?)\s*(?:is|:|#)?\s*"
                r"([0-9](?:[\s-]?[0-9]){3,39})\b",
                re.IGNORECASE,
            ),
        ),
    )

    def __init__(self) -> None:
        self._gate = TransactionalConfirmationGate(receipt_ttl_seconds=self.FLOW_TTL_SECONDS)
        self._flows: dict[str, _Flow] = {}
        self._token_to_flow: dict[str, str] = {}
        self._lock = threading.RLock()

    @staticmethod
    def _digest(value: str) -> str:
        return hashlib.sha256(value.strip().encode("utf-8")).hexdigest()

    @staticmethod
    def _token_hash(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def _purge_expired(self, now: float) -> None:
        expired = [
            flow_id for flow_id, flow in self._flows.items()
            if flow.expires_at <= now or flow.consumed
        ]
        for flow_id in expired:
            flow = self._flows.pop(flow_id, None)
            if flow and flow.confirmation_token_hash:
                self._token_to_flow.pop(flow.confirmation_token_hash, None)

    def _extract_candidates(self, transcript: str) -> list[tuple[SlotType, str]]:
        text = (transcript or "").strip()
        if not text:
            return []

        candidates: list[tuple[SlotType, str]] = []
        seen: set[tuple[str, str]] = set()

        # Only accept a single unambiguous amount. Multiple amounts are already
        # surfaced as an extraction conflict and must be clarified separately.
        # Remove labelled authentication secrets before amount extraction. Otherwise
        # nearby words such as "order" can make a digit-only OTP look like money.
        amount_safe_text = re.sub(
            r"(?i)\b(otp|one[- ]time password|upi[ -]?pin|payment pin|pin|cvv|cvc|"
            r"security code|password|phone number|mobile number|account number)\b"
            r"[^0-9]{0,16}[0-9][0-9 -]{2,30}[0-9]",
            r"\1 [REDACTED]",
            text,
        )
        facts = extract_case_facts(amount_safe_text)
        amount_field = facts.get("fields", {}).get("amount", {})
        extracted_amount = amount_field.get("value") if isinstance(amount_field, dict) else None
        conflicts = facts.get("conflicts", [])
        explicit_amounts: set[Decimal] = set()
        number_pattern = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?"
        amount_patterns = (
            rf"(?:₹|\bINR\s*)\s*({number_pattern})",
            rf"\b({number_pattern})\s*(?:rupees?|rs\.?|INR|रुपये|रुपए|रुपया|रु\.?)(?!\w)",
        )
        for pattern in amount_patterns:
            for match in re.finditer(pattern, amount_safe_text, flags=re.IGNORECASE):
                try:
                    explicit_amounts.add(Decimal(match.group(1).replace(",", "")).quantize(Decimal("0.01")))
                except (InvalidOperation, ValueError):
                    continue

        canonical_amount = ""
        # One explicit currency marker wins over generic contextual candidates
        # such as an order number near the word "order". If two explicit
        # currency-marked amounts exist, do not choose between them.
        if len(explicit_amounts) == 1:
            canonical_amount = format(next(iter(explicit_amounts)), "f")
        elif not explicit_amounts and not any(item.get("field") == "amount" for item in conflicts) and extracted_amount is not None:
            try:
                canonical_amount = format(
                    Decimal(str(extracted_amount)).quantize(Decimal("0.01")), "f"
                )
            except (InvalidOperation, ValueError):
                canonical_amount = ""
        if canonical_amount:
            candidates.append((SlotType.CASE_AMOUNT, canonical_amount))
            seen.add((SlotType.CASE_AMOUNT.value, canonical_amount))

        # Read back only expressly labelled order/transaction identifiers.
        # OTPs, UPI PINs, passwords, phone numbers, account numbers and generic
        # digit strings are deliberately not collected by these patterns.
        for slot_type, pattern in self._ID_PATTERNS:
            for match in pattern.finditer(text):
                value = re.sub(r"\D", "", match.group(1))
                if not value:
                    continue
                key = (slot_type.value, value)
                if key not in seen:
                    candidates.append((slot_type, value))
                    seen.add(key)

        return candidates

    def requires_confirmation(self, transcript: str) -> bool:
        return bool(self._extract_candidates(transcript))

    def prepare(self, transcript: str, *, owner_id: str) -> dict[str, Any]:
        clean_transcript = (transcript or "").strip()
        if len(clean_transcript) < 8:
            return {
                "requires_confirmation": False,
                "ready": False,
                "slots": [],
                "reason_code": "TRANSCRIPT_TOO_SHORT",
            }

        candidates = self._extract_candidates(clean_transcript)
        if not candidates:
            return {
                "requires_confirmation": False,
                "ready": True,
                "slots": [],
                "reason_code": "NO_SUPPORTED_NUMERIC_FIELDS",
            }
        if len(candidates) > self.MAX_NUMERIC_SLOTS:
            return {
                "requires_confirmation": True,
                "ready": False,
                "manual_review_required": True,
                "slots": [],
                "reason_code": "TOO_MANY_NUMERIC_FIELDS_FOR_READBACK",
                "message": "There are too many numeric details to confirm safely in one pass. Please shorten or split the story.",
            }

        now = time.time()
        with self._lock:
            self._purge_expired(now)
            if len(self._flows) >= self.MAX_ACTIVE_FLOWS:
                return {
                    "requires_confirmation": True,
                    "ready": False,
                    "manual_review_required": True,
                    "slots": [],
                    "reason_code": "CONFIRMATION_CAPACITY_REACHED",
                    "message": "The confirmation session could not be created. Please try again.",
                }

            flow_id = secrets.token_urlsafe(24)
            digest = self._digest(clean_transcript)
            flow = _Flow(
                flow_id=flow_id,
                owner_id=owner_id,
                transcript_digest=digest,
                created_at=now,
                expires_at=now + self.FLOW_TTL_SECONDS,
            )
            public_slots = []
            for slot_type, candidate in candidates:
                result = self._gate.prepare(slot_type, candidate, context={"currency": "INR"})
                session = result.session
                if result.status != GateStatus.CONFIRMATION_REQUIRED or session is None:
                    # Do not silently omit a field if any field cannot be read back.
                    return {
                        "requires_confirmation": True,
                        "ready": False,
                        "manual_review_required": True,
                        "slots": [],
                        "reason_code": result.reason_code,
                        "message": result.prompt,
                    }
                flow.sessions[session.session_id] = session
                if slot_type == SlotType.CASE_AMOUNT:
                    flow.amount_candidate = candidate
                public_slots.append({
                    "session_id": session.session_id,
                    "slot_type": slot_type.value,
                    "prompt": result.prompt,
                })

            self._flows[flow_id] = flow
            return {
                "requires_confirmation": True,
                "ready": False,
                "manual_review_required": False,
                "flow_id": flow_id,
                "slots": public_slots,
                "reason_code": "READBACK_REQUIRED",
                "expires_in_seconds": self.FLOW_TTL_SECONDS,
            }

    def respond(
        self,
        flow_id: str,
        session_id: str,
        *,
        confirmed: bool,
        owner_id: str,
    ) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            self._purge_expired(now)
            flow = self._flows.get(flow_id)
            if not flow or flow.owner_id != owner_id or flow.expires_at <= now or flow.consumed:
                return {
                    "ready": False,
                    "cancelled": True,
                    "reason_code": "CONFIRMATION_FLOW_EXPIRED_OR_NOT_FOUND",
                    "message": "This confirmation has expired. Please review the story and start again.",
                }
            session = flow.sessions.get(session_id)
            if not session:
                return {
                    "ready": False,
                    "cancelled": False,
                    "reason_code": "CONFIRMATION_SLOT_NOT_FOUND",
                    "message": "This detail is no longer awaiting confirmation.",
                }
            if not confirmed:
                self._flows.pop(flow_id, None)
                return {
                    "ready": False,
                    "cancelled": True,
                    "reason_code": "USER_REJECTED_READBACK",
                    "message": "Nothing was saved. Edit the transcript or record your story again, then review the details.",
                }

            result = self._gate.record_response(session, "yes", channel="ui")
            if result.status != GateStatus.CONFIRMED or result.receipt is None:
                return {
                    "ready": False,
                    "cancelled": False,
                    "reason_code": result.reason_code,
                    "message": result.prompt,
                }
            flow.receipts[session_id] = result.receipt
            remaining = [
                {
                    "session_id": sid,
                    "slot_type": pending.slot_type.value,
                    "prompt": self._gate._prompt(pending.slot_type, pending.candidate_value, pending.context),
                }
                for sid, pending in flow.sessions.items()
                if sid not in flow.receipts
            ]
            if remaining:
                return {
                    "ready": False,
                    "cancelled": False,
                    "confirmed_count": len(flow.receipts),
                    "remaining_slots": remaining,
                }

            token = secrets.token_urlsafe(32)
            flow.confirmation_token_hash = self._token_hash(token)
            flow.ready = True
            flow.expires_at = now + self.FLOW_TTL_SECONDS
            self._token_to_flow[flow.confirmation_token_hash] = flow_id
            return {
                "ready": True,
                "cancelled": False,
                "confirmed_count": len(flow.receipts),
                "confirmation_token": token,
                "expires_in_seconds": self.FLOW_TTL_SECONDS,
            }

    def verify_and_consume(
        self,
        confirmation_token: str,
        transcript: str,
        *,
        owner_id: str,
        form_amount: float | int | None = None,
    ) -> bool:
        if not confirmation_token:
            return False
        now = time.time()
        token_hash = self._token_hash(confirmation_token)
        with self._lock:
            self._purge_expired(now)
            flow_id = self._token_to_flow.get(token_hash)
            flow = self._flows.get(flow_id or "")
            if (
                not flow
                or flow.owner_id != owner_id
                or not flow.ready
                or flow.consumed
                or flow.expires_at <= now
                or not hmac.compare_digest(flow.transcript_digest, self._digest(transcript))
            ):
                return False

            # If the voice transcript contained an amount, the numeric form field
            # must still match it. An edit requires a fresh read-back.
            if flow.amount_candidate:
                try:
                    supplied = Decimal(str(form_amount)).quantize(Decimal("0.01"))
                    expected = Decimal(flow.amount_candidate).quantize(Decimal("0.01"))
                except (InvalidOperation, ValueError, TypeError):
                    return False
                if supplied != expected:
                    return False

            if len(flow.receipts) != len(flow.sessions):
                return False
            for session_id, session in flow.sessions.items():
                receipt = flow.receipts.get(session_id)
                if not self._gate.consume_for_action(session, receipt):
                    return False

            flow.consumed = True
            self._token_to_flow.pop(token_hash, None)
            return True


voice_case_confirmation_service = VoiceCaseConfirmationService()
