"""Encrypted, persistent voice provenance and transactional confirmation flows.

Flow state is stored as authenticated ciphertext in a short-lived SQLite table.
A shared persistent local volume supports multiple application workers on one host;
it is not a substitute for a distributed database on multi-host/serverless platforms.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Iterator

from cryptography.fernet import Fernet, InvalidToken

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
    amount_candidate: str = field(default="", repr=False)


class VoiceCaseConfirmationService:
    """Confirm numeric facts and prove that a transcript came through server STT."""

    FLOW_TTL_SECONDS = 120
    ATTESTATION_TTL_SECONDS = 600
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
        self._lock = threading.RLock()
        # Resolve configuration lazily: backend.main loads its .env after imports.
        # Voice state shares the application's primary SQLite database so a protected
        # case insert and one-time proof consumption can commit or roll back together.
        self._db_path: Path | None = None
        self._fernet: Fernet | None = None
        self._mac_key: bytes | None = None
        self._connection_factory: Callable[[], Any] | None = None

    def set_connection_factory(self, factory: Callable[[], Any]) -> None:
        """Use the application's primary DB transaction for voice state."""
        self._connection_factory = factory

    @staticmethod
    def _for_update(con: Any, sql: str) -> str:
        return sql + (" FOR UPDATE" if getattr(con, "is_postgres", False) else "")

    def storage_ready(self) -> bool:
        """Report whether encrypted voice state can be persisted in this environment."""
        try:
            self._ensure_storage()
            return True
        except RuntimeError:
            return False

    def _ensure_storage(self) -> None:
        if self._fernet is not None and self._mac_key is not None:
            return
        data_dir = Path(
            os.getenv("BOLKE_DATA_DIR", str(Path(__file__).resolve().parents[1] / "runtime"))
        ).expanduser().resolve()
        self._db_path = data_dir / "bolkeresolve.sqlite3"
        try:
            data_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise RuntimeError("Voice confirmation storage is unavailable.") from exc

        configured = os.getenv("BOLKE_VOICE_CONFIRMATION_ENCRYPTION_KEY", "").strip()
        if not configured and os.getenv("BOLKE_ENV", "development").strip().lower() != "production":
            key_path = data_dir / ".voice-confirmation.key"
            try:
                fd = os.open(str(key_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(fd, "wb") as out:
                    out.write(Fernet.generate_key())
            except FileExistsError:
                pass
            except OSError as exc:
                raise RuntimeError("Could not initialise the local voice-confirmation key.") from exc
            try:
                configured = key_path.read_text(encoding="ascii").strip()
            except OSError as exc:
                raise RuntimeError("The local voice-confirmation key is unavailable.") from exc
        if not configured:
            raise RuntimeError(
                "Voice confirmation is disabled until BOLKE_VOICE_CONFIRMATION_ENCRYPTION_KEY is configured."
            )
        try:
            key_bytes = configured.encode("ascii")
            fernet = Fernet(key_bytes)
        except (ValueError, UnicodeEncodeError) as exc:
            raise RuntimeError("The voice-confirmation encryption key is invalid.") from exc

        self._fernet = fernet
        self._mac_key = hashlib.sha256(key_bytes + b":bolkeresolve:voice-confirmation:v1").digest()
        # Confirmation fingerprints must remain verifiable across worker restarts.
        self._gate._audit_key = hashlib.sha256(key_bytes + b":bolkeresolve:voice-confirmation-audit:v1").digest()
        try:
            if self._connection_factory is not None:
                with self._connection_factory() as con:
                    self._create_storage_tables(con)
            else:
                with sqlite3.connect(self._db_path, timeout=10) as con:
                    con.execute("PRAGMA busy_timeout=10000")
                    self._create_storage_tables(con)
        except Exception as exc:
            self._fernet = None
            self._mac_key = None
            raise RuntimeError("Voice confirmation storage could not be initialised.") from exc

    @staticmethod
    def _create_storage_tables(con: Any) -> None:
        blob_type = "BYTEA" if getattr(con, "is_postgres", False) else "BLOB"
        con.execute(
            f"""
            CREATE TABLE IF NOT EXISTS voice_confirmation_flows (
                flow_id TEXT PRIMARY KEY,
                owner_hash TEXT NOT NULL,
                expires_at REAL NOT NULL,
                token_hash TEXT NOT NULL DEFAULT '',
                payload_ciphertext {blob_type} NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )
        con.execute("CREATE INDEX IF NOT EXISTS idx_voice_flow_expiry ON voice_confirmation_flows(expires_at)")
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_voice_flow_token ON voice_confirmation_flows(token_hash) WHERE token_hash <> ''")
        con.execute(
            f"""
            CREATE TABLE IF NOT EXISTS voice_transcription_attestations (
                token_hash TEXT PRIMARY KEY,
                owner_hash TEXT NOT NULL,
                expires_at REAL NOT NULL,
                payload_ciphertext {blob_type} NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )
        con.execute("CREATE INDEX IF NOT EXISTS idx_voice_attestation_expiry ON voice_transcription_attestations(expires_at)")

    @contextmanager
    def _transaction(
        self, connection: sqlite3.Connection | None = None,
    ) -> Iterator[sqlite3.Connection]:
        self._ensure_storage()
        if connection is not None:
            # The app injects the connection from its own get_db() context. This keeps
            # token consumption and protected case creation in one transaction.
            if self._connection_factory is not None:
                yield connection
                return
            # Standalone SQLite service instances retain the original shared-file guard.
            rows = connection.execute("PRAGMA database_list").fetchall()
            main_path = next((str(row[2]) for row in rows if str(row[1]) == "main"), "")
            if not main_path or Path(main_path).resolve() != self._db_path:
                raise RuntimeError("Voice confirmation must share the case database transaction.")
            yield connection
            return

        if self._connection_factory is not None:
            with self._connection_factory() as con:
                if not getattr(con, "is_postgres", False):
                    con.execute("BEGIN IMMEDIATE")
                yield con
            return

        con = sqlite3.connect(self._db_path, timeout=10, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout=10000")
        try:
            con.execute("BEGIN IMMEDIATE")
            yield con
            con.execute("COMMIT")
        except Exception:
            try:
                con.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            con.close()

    def _seal(self, value: dict[str, Any]) -> bytes:
        self._ensure_storage()
        assert self._fernet is not None
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return self._fernet.encrypt(raw)

    def _open(self, value: bytes) -> dict[str, Any]:
        self._ensure_storage()
        assert self._fernet is not None
        try:
            payload = json.loads(self._fernet.decrypt(bytes(value)).decode("utf-8"))
        except (InvalidToken, UnicodeDecodeError, ValueError, TypeError, json.JSONDecodeError) as exc:
            raise RuntimeError("Encrypted voice confirmation state could not be authenticated.") from exc
        if not isinstance(payload, dict):
            raise RuntimeError("Encrypted voice confirmation state is malformed.")
        return payload

    def _owner_hash(self, owner_id: str) -> str:
        self._ensure_storage()
        assert self._mac_key is not None
        return hmac.new(self._mac_key, b"owner:" + owner_id.encode("utf-8"), hashlib.sha256).hexdigest()

    @staticmethod
    def _digest(value: str) -> str:
        return hashlib.sha256(value.strip().encode("utf-8")).hexdigest()

    @staticmethod
    def _token_hash(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    @staticmethod
    def _session_to_dict(session: ConfirmationSession) -> dict[str, Any]:
        return {
            "session_id": session.session_id,
            "slot_type": session.slot_type.value,
            "candidate_value": session.candidate_value,
            "candidate_fingerprint": session.candidate_fingerprint,
            "context": session.context,
            "status": session.status.value,
            "attempt": session.attempt,
            "reason_code": session.reason_code,
        }

    @staticmethod
    def _session_from_dict(data: dict[str, Any]) -> ConfirmationSession:
        return ConfirmationSession(
            session_id=str(data["session_id"]),
            slot_type=SlotType(data["slot_type"]),
            candidate_value=str(data["candidate_value"]),
            candidate_fingerprint=str(data["candidate_fingerprint"]),
            context={str(k): str(v) for k, v in dict(data.get("context") or {}).items()},
            status=GateStatus(data["status"]),
            attempt=int(data.get("attempt", 1)),
            reason_code=str(data.get("reason_code") or ""),
        )

    @staticmethod
    def _receipt_to_dict(receipt: ConfirmationReceipt) -> dict[str, Any]:
        return {
            "session_id": receipt.session_id,
            "slot_type": receipt.slot_type,
            "candidate_fingerprint": receipt.candidate_fingerprint,
            "issued_at_utc": receipt.issued_at_utc,
            "expires_at_utc": receipt.expires_at_utc,
        }

    @staticmethod
    def _receipt_from_dict(data: dict[str, Any]) -> ConfirmationReceipt:
        return ConfirmationReceipt(
            session_id=str(data["session_id"]),
            slot_type=str(data["slot_type"]),
            candidate_fingerprint=str(data["candidate_fingerprint"]),
            issued_at_utc=str(data["issued_at_utc"]),
            expires_at_utc=str(data["expires_at_utc"]),
        )

    def _flow_to_dict(self, flow: _Flow) -> dict[str, Any]:
        return {
            "flow_id": flow.flow_id,
            "owner_id": flow.owner_id,
            "transcript_digest": flow.transcript_digest,
            "created_at": flow.created_at,
            "expires_at": flow.expires_at,
            "sessions": {key: self._session_to_dict(value) for key, value in flow.sessions.items()},
            "receipts": {key: self._receipt_to_dict(value) for key, value in flow.receipts.items()},
            "confirmation_token_hash": flow.confirmation_token_hash,
            "ready": flow.ready,
            "amount_candidate": flow.amount_candidate,
        }

    def _flow_from_dict(self, data: dict[str, Any]) -> _Flow:
        return _Flow(
            flow_id=str(data["flow_id"]),
            owner_id=str(data["owner_id"]),
            transcript_digest=str(data["transcript_digest"]),
            created_at=float(data["created_at"]),
            expires_at=float(data["expires_at"]),
            sessions={key: self._session_from_dict(value) for key, value in dict(data.get("sessions") or {}).items()},
            receipts={key: self._receipt_from_dict(value) for key, value in dict(data.get("receipts") or {}).items()},
            confirmation_token_hash=str(data.get("confirmation_token_hash") or ""),
            ready=bool(data.get("ready")),
            amount_candidate=str(data.get("amount_candidate") or ""),
        )

    def _save_flow(self, con: sqlite3.Connection, flow: _Flow) -> None:
        con.execute(
            """
            INSERT INTO voice_confirmation_flows
                (flow_id, owner_hash, expires_at, token_hash, payload_ciphertext, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(flow_id) DO UPDATE SET
                owner_hash=excluded.owner_hash,
                expires_at=excluded.expires_at,
                token_hash=excluded.token_hash,
                payload_ciphertext=excluded.payload_ciphertext
            """,
            (
                flow.flow_id, self._owner_hash(flow.owner_id), flow.expires_at,
                flow.confirmation_token_hash, self._seal(self._flow_to_dict(flow)), flow.created_at,
            ),
        )

    def _load_flow(self, row: sqlite3.Row | None) -> _Flow | None:
        if row is None:
            return None
        return self._flow_from_dict(self._open(row["payload_ciphertext"]))

    def issue_transcription_attestation(self, transcript: str, *, owner_id: str) -> str:
        """Issue a one-time proof only after this server has completed speech-to-text."""
        clean = (transcript or "").strip()
        if len(clean) < 8:
            raise ValueError("A usable transcript is required for attestation.")
        now = time.time()
        token = secrets.token_urlsafe(32)
        token_hash = self._token_hash(token)
        payload = {
            "owner_id": owner_id,
            "transcript_digest": self._digest(clean),
            "issued_at": now,
        }
        with self._lock, self._transaction() as con:
            con.execute("DELETE FROM voice_transcription_attestations WHERE expires_at <= ?", (now,))
            con.execute(
                """
                INSERT INTO voice_transcription_attestations
                    (token_hash, owner_hash, expires_at, payload_ciphertext, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    token_hash, self._owner_hash(owner_id), now + self.ATTESTATION_TTL_SECONDS,
                    self._seal(payload), now,
                ),
            )
        return token

    def verify_transcription_attestation(
        self, token: str, transcript: str, *, owner_id: str, consume: bool = False,
        connection: sqlite3.Connection | None = None,
    ) -> bool:
        if not token:
            return False
        now = time.time()
        token_hash = self._token_hash(token)
        owner_hash = self._owner_hash(owner_id)
        clean = (transcript or "").strip()
        with self._lock, self._transaction(connection) as con:
            con.execute("DELETE FROM voice_transcription_attestations WHERE expires_at <= ?", (now,))
            row = con.execute(
                self._for_update(con, "SELECT owner_hash, expires_at, payload_ciphertext FROM voice_transcription_attestations WHERE token_hash=?") if consume else "SELECT owner_hash, expires_at, payload_ciphertext FROM voice_transcription_attestations WHERE token_hash=?",
                (token_hash,),
            ).fetchone()
            if not row or row["expires_at"] <= now or not hmac.compare_digest(str(row["owner_hash"]), owner_hash):
                return False
            payload = self._open(row["payload_ciphertext"])
            if (
                payload.get("owner_id") != owner_id
                or not hmac.compare_digest(str(payload.get("transcript_digest", "")), self._digest(clean))
            ):
                return False
            if consume:
                con.execute("DELETE FROM voice_transcription_attestations WHERE token_hash=?", (token_hash,))
            return True

    def revoke_transcription_attestation(
        self, token: str, *, owner_id: str, edited_transcript: str,
    ) -> bool:
        """Revoke an unused ASR proof only when the user supplies changed text."""
        if not token:
            return False
        edited = (edited_transcript or "").strip()
        if len(edited) < 8:
            return False
        token_hash = self._token_hash(token)
        owner_hash = self._owner_hash(owner_id)
        with self._lock, self._transaction() as con:
            row = con.execute(
                self._for_update(con, "SELECT owner_hash, payload_ciphertext FROM voice_transcription_attestations WHERE token_hash=?"),
                (token_hash,),
            ).fetchone()
            if not row or not hmac.compare_digest(str(row["owner_hash"]), owner_hash):
                return False
            payload = self._open(row["payload_ciphertext"])
            if payload.get("owner_id") != owner_id:
                return False
            # A client cannot discard provenance while submitting the unchanged
            # machine transcript. Any edit is an explicit user correction.
            if hmac.compare_digest(
                str(payload.get("transcript_digest", "")), self._digest(edited)
            ):
                return False
            con.execute(
                "DELETE FROM voice_transcription_attestations WHERE token_hash=?",
                (token_hash,),
            )
            return True

    def has_transcription_attestation(self, transcript: str, *, owner_id: str) -> bool:
        """Detect a pending server-issued transcript proof without trusting a client flag."""
        clean = (transcript or "").strip()
        if len(clean) < 8:
            return False
        now = time.time()
        owner_hash = self._owner_hash(owner_id)
        expected_digest = self._digest(clean)
        with self._lock, self._transaction() as con:
            con.execute("DELETE FROM voice_transcription_attestations WHERE expires_at <= ?", (now,))
            rows = con.execute(
                "SELECT payload_ciphertext FROM voice_transcription_attestations "
                "WHERE owner_hash=? AND expires_at>?",
                (owner_hash, now),
            ).fetchall()
            for row in rows:
                payload = self._open(row["payload_ciphertext"])
                if (
                    payload.get("owner_id") == owner_id
                    and hmac.compare_digest(str(payload.get("transcript_digest", "")), expected_digest)
                ):
                    return True
        return False

    def consume_matching_transcription_attestations(
        self, transcript: str, *, owner_id: str,
        connection: sqlite3.Connection | None = None,
    ) -> bool:
        """Consume all still-valid proofs for this exact transcript in the caller's transaction."""
        clean = (transcript or "").strip()
        if len(clean) < 8:
            return False
        now = time.time()
        owner_hash = self._owner_hash(owner_id)
        expected_digest = self._digest(clean)
        with self._lock, self._transaction(connection) as con:
            con.execute("DELETE FROM voice_transcription_attestations WHERE expires_at <= ?", (now,))
            rows = con.execute(
                "SELECT token_hash, payload_ciphertext FROM voice_transcription_attestations "
                "WHERE owner_hash=? AND expires_at>?" + (" FOR UPDATE" if getattr(con, "is_postgres", False) else ""),
                (owner_hash, now),
            ).fetchall()
            matching = []
            for row in rows:
                payload = self._open(row["payload_ciphertext"])
                if (
                    payload.get("owner_id") == owner_id
                    and hmac.compare_digest(str(payload.get("transcript_digest", "")), expected_digest)
                ):
                    matching.append(str(row["token_hash"]))
            if not matching:
                return False
            con.executemany(
                "DELETE FROM voice_transcription_attestations WHERE token_hash=?",
                [(token_hash,) for token_hash in matching],
            )
            return True

    @staticmethod
    def _normalise_decimal_digits(value: str) -> str:
        """Normalise Unicode decimal digits so Hindi speech cannot bypass read-back."""
        return "".join(
            str(unicodedata.digit(character)) if character.isdecimal() else character
            for character in value
        )

    def _extract_candidates(self, transcript: str) -> list[tuple[SlotType, str]]:
        # Extraction and high-impact identifier checks must use the same digit
        # normalisation. In particular, Devanagari order/UTR digits must not
        # silently evade the confirmation gate.
        text = self._normalise_decimal_digits((transcript or "").strip())
        if not text:
            return []
        candidates: list[tuple[SlotType, str]] = []
        seen: set[tuple[str, str]] = set()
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
        if len(explicit_amounts) == 1:
            canonical_amount = format(next(iter(explicit_amounts)), "f")
        elif not explicit_amounts and not any(item.get("field") == "amount" for item in conflicts) and extracted_amount is not None:
            try:
                canonical_amount = format(Decimal(str(extracted_amount)).quantize(Decimal("0.01")), "f")
            except (InvalidOperation, ValueError):
                canonical_amount = ""
        if canonical_amount:
            candidates.append((SlotType.CASE_AMOUNT, canonical_amount))
            seen.add((SlotType.CASE_AMOUNT.value, canonical_amount))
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
            return {"requires_confirmation": False, "ready": False, "slots": [], "reason_code": "TRANSCRIPT_TOO_SHORT"}
        candidates = self._extract_candidates(clean_transcript)
        if not candidates:
            return {"requires_confirmation": False, "ready": True, "slots": [], "reason_code": "NO_SUPPORTED_NUMERIC_FIELDS"}
        if len(candidates) > self.MAX_NUMERIC_SLOTS:
            return {
                "requires_confirmation": True, "ready": False, "manual_review_required": True, "slots": [],
                "reason_code": "TOO_MANY_NUMERIC_FIELDS_FOR_READBACK",
                "message": "There are too many numeric details to confirm safely in one pass. Please shorten or split the story.",
            }
        now = time.time()
        with self._lock, self._transaction() as con:
            con.execute("DELETE FROM voice_confirmation_flows WHERE expires_at <= ?", (now,))
            active = con.execute("SELECT COUNT(*) FROM voice_confirmation_flows").fetchone()[0]
            if active >= self.MAX_ACTIVE_FLOWS:
                return {
                    "requires_confirmation": True, "ready": False, "manual_review_required": True, "slots": [],
                    "reason_code": "CONFIRMATION_CAPACITY_REACHED",
                    "message": "The confirmation session could not be created. Please try again.",
                }
            flow = _Flow(
                flow_id=secrets.token_urlsafe(24),
                owner_id=owner_id,
                transcript_digest=self._digest(clean_transcript),
                created_at=now,
                expires_at=now + self.FLOW_TTL_SECONDS,
            )
            public_slots = []
            for slot_type, candidate in candidates:
                result = self._gate.prepare(slot_type, candidate, context={"currency": "INR"})
                session = result.session
                if result.status != GateStatus.CONFIRMATION_REQUIRED or session is None:
                    return {
                        "requires_confirmation": True, "ready": False, "manual_review_required": True,
                        "slots": [], "reason_code": result.reason_code, "message": result.prompt,
                    }
                flow.sessions[session.session_id] = session
                if slot_type == SlotType.CASE_AMOUNT:
                    flow.amount_candidate = candidate
                public_slots.append({
                    "session_id": session.session_id, "slot_type": slot_type.value, "prompt": result.prompt,
                })
            self._save_flow(con, flow)
            return {
                "requires_confirmation": True, "ready": False, "manual_review_required": False,
                "flow_id": flow.flow_id, "slots": public_slots, "reason_code": "READBACK_REQUIRED",
                "expires_in_seconds": self.FLOW_TTL_SECONDS,
            }

    def respond(
        self, flow_id: str, session_id: str, *, confirmed: bool, owner_id: str,
    ) -> dict[str, Any]:
        now = time.time()
        with self._lock, self._transaction() as con:
            con.execute("DELETE FROM voice_confirmation_flows WHERE expires_at <= ?", (now,))
            row = con.execute(
                self._for_update(con, "SELECT * FROM voice_confirmation_flows WHERE flow_id=?"), (flow_id,)
            ).fetchone()
            if not row or not hmac.compare_digest(str(row["owner_hash"]), self._owner_hash(owner_id)):
                return {
                    "ready": False, "cancelled": True, "reason_code": "CONFIRMATION_FLOW_EXPIRED_OR_NOT_FOUND",
                    "message": "This confirmation has expired. Please review the story and start again.",
                }
            flow = self._load_flow(row)
            if not flow or flow.owner_id != owner_id or flow.expires_at <= now:
                return {
                    "ready": False, "cancelled": True, "reason_code": "CONFIRMATION_FLOW_EXPIRED_OR_NOT_FOUND",
                    "message": "This confirmation has expired. Please review the story and start again.",
                }
            session = flow.sessions.get(session_id)
            if not session:
                return {
                    "ready": False, "cancelled": False, "reason_code": "CONFIRMATION_SLOT_NOT_FOUND",
                    "message": "This detail is no longer awaiting confirmation.",
                }
            if not confirmed:
                con.execute("DELETE FROM voice_confirmation_flows WHERE flow_id=?", (flow_id,))
                return {
                    "ready": False, "cancelled": True, "reason_code": "USER_REJECTED_READBACK",
                    "message": "Nothing was saved. Edit the transcript or record your story again, then review the details.",
                }
            result = self._gate.record_response(session, "yes", channel="ui")
            if result.status != GateStatus.CONFIRMED or result.receipt is None:
                return {
                    "ready": False, "cancelled": False, "reason_code": result.reason_code, "message": result.prompt,
                }
            flow.receipts[session_id] = result.receipt
            remaining = [
                {
                    "session_id": sid, "slot_type": pending.slot_type.value,
                    "prompt": self._gate._prompt(pending.slot_type, pending.candidate_value, pending.context),
                }
                for sid, pending in flow.sessions.items() if sid not in flow.receipts
            ]
            if remaining:
                self._save_flow(con, flow)
                return {"ready": False, "cancelled": False, "confirmed_count": len(flow.receipts), "remaining_slots": remaining}
            token = secrets.token_urlsafe(32)
            flow.confirmation_token_hash = self._token_hash(token)
            flow.ready = True
            flow.expires_at = now + self.FLOW_TTL_SECONDS
            self._save_flow(con, flow)
            return {
                "ready": True, "cancelled": False, "confirmed_count": len(flow.receipts),
                "confirmation_token": token, "expires_in_seconds": self.FLOW_TTL_SECONDS,
            }

    def verify_and_consume(
        self, confirmation_token: str, transcript: str, *, owner_id: str,
        form_amount: float | int | None = None,
        connection: sqlite3.Connection | None = None,
    ) -> bool:
        if not confirmation_token:
            return False
        now = time.time()
        token_hash = self._token_hash(confirmation_token)
        with self._lock, self._transaction(connection) as con:
            con.execute("DELETE FROM voice_confirmation_flows WHERE expires_at <= ?", (now,))
            row = con.execute(
                self._for_update(con, "SELECT * FROM voice_confirmation_flows WHERE token_hash=?"), (token_hash,)
            ).fetchone()
            if not row or not hmac.compare_digest(str(row["owner_hash"]), self._owner_hash(owner_id)):
                return False
            flow = self._load_flow(row)
            if (
                not flow or flow.owner_id != owner_id or not flow.ready
                or flow.expires_at <= now
                or not hmac.compare_digest(flow.transcript_digest, self._digest(transcript))
            ):
                return False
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
                if not self._gate.validate_for_action(session, receipt):
                    return False
            # Deletion is committed with the protected case insert when the caller
            # supplies its case-database connection. A rollback leaves both reusable.
            con.execute("DELETE FROM voice_confirmation_flows WHERE flow_id=?", (flow.flow_id,))
            return True


voice_case_confirmation_service = VoiceCaseConfirmationService()
