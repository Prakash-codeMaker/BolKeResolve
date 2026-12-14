"""End-to-end tests for voice case read-back and save enforcement."""
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

_TEST_DATA = tempfile.TemporaryDirectory(prefix="bolke-voice-confirm-")
os.environ["BOLKE_DATA_DIR"] = _TEST_DATA.name

from fastapi.testclient import TestClient  # noqa: E402
from starlette.requests import Request  # noqa: E402
from backend.main import app, _voice_confirmation_owner, voice_case_confirmation_service  # noqa: E402


TRANSCRIPT = (
    "I used Zomato and did not get my ₹850 refund back. "
    "My order number 482719 is affected."
)


class VoiceCaseConfirmationFlowTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app, headers={"user-agent": "testclient"})
        self.guest_cookie = "unit-test-" + secrets.token_urlsafe(32)
        self.client.cookies.set("bolke_voice_guest", self.guest_cookie)

    def _owner_id(self):
        scope = {
            "type": "http", "http_version": "1.1", "method": "POST", "scheme": "http",
            "path": "/", "raw_path": b"/", "query_string": b"",
            "headers": [
                (b"user-agent", b"testclient"),
                (b"cookie", f"bolke_voice_guest={self.guest_cookie}".encode()),
            ],
            "client": ("testclient", 50000), "server": ("testserver", 80),
        }
        return _voice_confirmation_owner(Request(scope))

    def _attestation(self, transcript=TRANSCRIPT):
        return voice_case_confirmation_service.issue_transcription_attestation(
            transcript, owner_id=self._owner_id()
        )

    def _prepare_and_confirm(self, transcript=TRANSCRIPT):
        attestation = self._attestation(transcript)
        prepared = self.client.post(
            "/api/voice/confirmation/prepare",
            json={"transcript": transcript, "transcription_attestation": attestation},
        )
        self.current_attestation = attestation
        self.assertEqual(prepared.status_code, 200, prepared.text)
        data = prepared.json()
        self.assertTrue(data["requires_confirmation"])
        self.assertGreaterEqual(len(data["slots"]), 2, repr(data))

        token = ""
        for slot in data["slots"]:
            response = self.client.post(
                "/api/voice/confirmation/respond",
                json={
                    "flow_id": data["flow_id"],
                    "session_id": slot["session_id"],
                    "confirmed": True,
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            if body.get("ready"):
                token = body["confirmation_token"]
        self.assertTrue(token)
        return token, data

    def _case_payload(self, *, transcript=TRANSCRIPT, token="", voice=True, attestation=None):
        return {
            "issue_type": "Refund not received",
            "merchant": "Zomato",
            "amount": 850,
            "payment_date": "",
            "language_code": "en-IN",
            "payment_status": "refund_pending",
            "contacted_support": False,
            "description": transcript,
            "voice_input": voice,
            "voice_confirmation_token": token,
            "voice_transcription_attestation": attestation if attestation is not None else getattr(self, "current_attestation", ""),
        }

    def test_full_voice_to_case_flow_requires_and_consumes_confirmation(self):
        token, prepared = self._prepare_and_confirm()
        prompts = " ".join(slot["prompt"] for slot in prepared["slots"])
        self.assertIn("850", prompts)
        self.assertIn("4 8 2 7 1 9", prompts)

        saved = self.client.post("/api/cases", json=self._case_payload(token=token))
        self.assertEqual(saved.status_code, 201, saved.text)
        case = saved.json()
        self.assertTrue(case.get("case_id"))

        # One-time receipt replay must not permit a second voice-originated case.
        replay = self.client.post("/api/cases", json=self._case_payload(token=token))
        self.assertEqual(replay.status_code, 409)

    def test_case_insert_failure_rolls_back_both_voice_proofs(self):
        token, _ = self._prepare_and_confirm()
        failing_client = TestClient(
            app, headers={"user-agent": "testclient"}, raise_server_exceptions=False
        )
        failing_client.cookies.set(
            "bolke_voice_guest", self.guest_cookie
        )
        with patch("backend.main.record_product_quality_event", side_effect=RuntimeError("forced insert failure")):
            failed = failing_client.post(
                "/api/cases", json=self._case_payload(token=token)
            )
        self.assertEqual(failed.status_code, 500)

        # The failed insert must not burn the read-back or transcription token.
        saved = self.client.post("/api/cases", json=self._case_payload(token=token))
        self.assertEqual(saved.status_code, 201, saved.text)

    def test_health_reports_voice_confirmation_storage_readiness(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertTrue(data["voice_confirmation_storage_ready"])
        self.assertIn("voice_provider_configured", data)
        self.assertIn("voice_input_configured", data)

    def test_health_exposes_render_deployment_revision(self):
        with patch.dict(os.environ, {"RENDER_GIT_COMMIT": "synthetic-commit-sha"}):
            response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["deployment_revision"], "synthetic-commit-sha")

    def test_health_hides_voice_when_authentication_is_required(self):
        self.client.cookies.delete("bolke_session")
        with (
            patch("backend.main.AUTH_REQUIRED", True),
            patch("backend.main.lookup_session_user", return_value=None),
            patch("backend.main.voice_case_confirmation_service.storage_ready", return_value=True),
            patch.dict(os.environ, {"GNANI_API_KEY": "test-provider-key", "BOLKE_PUBLIC_VOICE_ENABLED": "false"}),
        ):
            response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertTrue(data["voice_provider_configured"])
        self.assertTrue(data["voice_confirmation_storage_ready"])
        self.assertFalse(data["voice_access_allowed"])
        self.assertFalse(data["voice_input_configured"])

    def test_health_enables_voice_for_signed_in_user_or_public_voice_opt_in(self):
        self.client.cookies.set("bolke_session", "mock-auth-session")
        with (
            patch("backend.main.AUTH_REQUIRED", True),
            patch("backend.main.lookup_session_user", return_value="user-123"),
            patch("backend.main.voice_case_confirmation_service.storage_ready", return_value=True),
            patch.dict(os.environ, {"GNANI_API_KEY": "test-provider-key", "BOLKE_PUBLIC_VOICE_ENABLED": "false"}),
        ):
            signed_in = self.client.get("/api/health")
        self.assertTrue(signed_in.json()["voice_access_allowed"])
        self.assertTrue(signed_in.json()["voice_input_configured"])

        with (
            patch("backend.main.AUTH_REQUIRED", True),
            patch("backend.main.lookup_session_user", return_value=None),
            patch("backend.main.voice_case_confirmation_service.storage_ready", return_value=True),
            patch.dict(os.environ, {"GNANI_API_KEY": "test-provider-key", "BOLKE_PUBLIC_VOICE_ENABLED": "true"}),
        ):
            public = self.client.get("/api/health")
        self.assertTrue(public.json()["voice_access_allowed"])
        self.assertTrue(public.json()["voice_input_configured"])

    def test_voice_case_with_numeric_fields_cannot_skip_confirmation(self):
        self.current_attestation = self._attestation()
        response = self.client.post("/api/cases", json=self._case_payload())
        self.assertEqual(response.status_code, 409)
        self.assertIn("Confirm the amount", response.json()["detail"])

    def test_hinglish_devanagari_digits_require_numeric_readback(self):
        transcript = (
            "I used Zomato and did not get my ₹८५० refund back. "
            "My order number ४८२७१९ is affected."
        )
        proof = self._attestation(transcript)
        response = self.client.post(
            "/api/voice/confirmation/prepare",
            json={"transcript": transcript, "transcription_attestation": proof},
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["requires_confirmation"])
        self.assertEqual(
            {slot["slot_type"] for slot in body["slots"]},
            {"case_amount", "order_id"},
        )

    def test_confirmation_token_is_bound_to_exact_transcript(self):
        token, _ = self._prepare_and_confirm()
        changed = TRANSCRIPT.replace("482719", "482718")
        response = self.client.post(
            "/api/cases",
            json=self._case_payload(transcript=changed, token=token),
        )
        self.assertEqual(response.status_code, 409)

    def test_rejecting_a_readback_does_not_issue_a_token(self):
        proof = self._attestation()
        prepared_response = self.client.post(
            "/api/voice/confirmation/prepare",
            json={"transcript": TRANSCRIPT, "transcription_attestation": proof},
        )
        self.assertEqual(prepared_response.status_code, 200, prepared_response.text)
        prepared = prepared_response.json()
        slot = prepared["slots"][0]
        rejected = self.client.post(
            "/api/voice/confirmation/respond",
            json={
                "flow_id": prepared["flow_id"],
                "session_id": slot["session_id"],
                "confirmed": False,
            },
        )
        self.assertEqual(rejected.status_code, 200)
        self.assertTrue(rejected.json()["cancelled"])
        self.assertNotIn("confirmation_token", rejected.json())

    def test_otp_is_not_read_back_or_included_as_a_confirmation_slot(self):
        transcript = "My OTP is 472916. My order number is 482719."
        proof = self._attestation(transcript)
        prepared = self.client.post(
            "/api/voice/confirmation/prepare",
            json={"transcript": transcript, "transcription_attestation": proof},
        )
        self.assertEqual(prepared.status_code, 200, prepared.text)
        data = prepared.json()
        prompts = " ".join(slot["prompt"] for slot in data["slots"])
        self.assertIn("4 8 2 7 1 9", prompts)
        self.assertNotIn("472916", prompts)

    def test_typed_case_does_not_claim_to_be_voice_originated(self):
        response = self.client.post(
            "/api/cases",
            json=self._case_payload(voice=False, attestation=""),
        )
        self.assertEqual(response.status_code, 201, response.text)

    def test_voice_case_cannot_be_saved_without_server_transcription_proof(self):
        response = self.client.post(
            "/api/cases",
            json=self._case_payload(voice=True, attestation=""),
        )
        self.assertEqual(response.status_code, 409)
        self.assertIn("voice transcript proof", response.json()["detail"])

    def test_voice_transcript_cannot_bypass_readback_by_omitting_client_flag(self):
        token, _ = self._prepare_and_confirm()
        payload = self._case_payload(token=token, voice=False, attestation="")
        saved = self.client.post("/api/cases", json=payload)
        self.assertEqual(saved.status_code, 201, saved.text)

    def test_voice_transcript_without_readback_cannot_be_mislabeled_as_typed(self):
        self.current_attestation = self._attestation()
        payload = self._case_payload(voice=False, attestation="")
        response = self.client.post("/api/cases", json=payload)
        self.assertEqual(response.status_code, 409)
        self.assertIn("Confirm the amount", response.json()["detail"])

    def test_transcript_proof_can_only_be_revoked_after_an_actual_edit(self):
        proof = self._attestation()
        unchanged = self.client.post(
            "/api/voice/confirmation/discard",
            json={"transcription_attestation": proof, "edited_transcript": TRANSCRIPT},
        )
        self.assertEqual(unchanged.status_code, 200, unchanged.text)
        self.assertFalse(unchanged.json()["discarded"])
        self.assertTrue(voice_case_confirmation_service.has_transcription_attestation(
            TRANSCRIPT, owner_id=self._owner_id()
        ))

        edited = TRANSCRIPT + " I have already contacted support."
        discarded = self.client.post(
            "/api/voice/confirmation/discard",
            json={"transcription_attestation": proof, "edited_transcript": edited},
        )
        self.assertEqual(discarded.status_code, 200, discarded.text)
        self.assertTrue(discarded.json()["discarded"])
        self.assertFalse(voice_case_confirmation_service.has_transcription_attestation(
            TRANSCRIPT, owner_id=self._owner_id()
        ))
        saved = self.client.post(
            "/api/cases",
            json=self._case_payload(transcript=edited, voice=False, attestation=""),
        )
        self.assertEqual(saved.status_code, 201, saved.text)

    def test_prepare_requires_server_transcription_proof(self):
        response = self.client.post(
            "/api/voice/confirmation/prepare",
            json={"transcript": TRANSCRIPT, "transcription_attestation": "x" * 48},
        )
        self.assertEqual(response.status_code, 409)

    def test_transcription_proof_is_one_time_and_transcript_bound(self):
        proof = self._attestation()
        self.assertTrue(voice_case_confirmation_service.verify_transcription_attestation(
            proof, TRANSCRIPT, owner_id=self._owner_id(), consume=False
        ))
        self.assertFalse(voice_case_confirmation_service.verify_transcription_attestation(
            proof, TRANSCRIPT + " changed", owner_id=self._owner_id(), consume=False
        ))
        self.assertTrue(voice_case_confirmation_service.verify_transcription_attestation(
            proof, TRANSCRIPT, owner_id=self._owner_id(), consume=True
        ))
        self.assertFalse(voice_case_confirmation_service.verify_transcription_attestation(
            proof, TRANSCRIPT, owner_id=self._owner_id(), consume=False
        ))

    def test_guest_proof_cannot_be_reused_from_another_browser(self):
        guest_a = "guest-browser-a-" + ("a" * 32)
        guest_b = "guest-browser-b-" + ("b" * 32)
        owner_a = "guest:" + __import__("hashlib").sha256(guest_a.encode()).hexdigest()
        client_b = TestClient(app)
        client_b.cookies.set("bolke_voice_guest", guest_b)
        proof = voice_case_confirmation_service.issue_transcription_attestation(
            TRANSCRIPT, owner_id=owner_a
        )
        response = client_b.post(
            "/api/voice/confirmation/prepare",
            json={"transcript": TRANSCRIPT, "transcription_attestation": proof},
        )
        self.assertEqual(response.status_code, 409)

    def test_guest_cookie_is_set_http_only_and_same_site(self):
        client = TestClient(app)
        response = client.get("/")
        self.assertEqual(response.status_code, 200)
        cookie = response.headers.get("set-cookie", "").lower()
        self.assertIn("bolke_voice_guest=", cookie)
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=lax", cookie)


class VoiceConfirmationFrontendTests(unittest.TestCase):
    def test_voice_intake_has_confirm_before_save_ui(self):
        root = Path(__file__).resolve().parents[1]
        html = (root / "frontend" / "index.html").read_text(encoding="utf-8")
        js = (root / "frontend" / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="voiceConfirmationPanel"', html)
        self.assertIn("/api/voice/confirmation/prepare", js)
        self.assertIn("/api/voice/confirmation/respond", js)
        self.assertIn("payload.voice_confirmation_token", js)
        self.assertIn("ensureVoiceConfirmation(payload.description)", js)
        self.assertIn("recordButton.disabled=!voiceInputAvailable", js)
        self.assertIn("if(!voiceInputAvailable)", js)
        self.assertIn("/api/voice/confirmation/discard", js)
        self.assertIn("edited_transcript:current", js)


if __name__ == "__main__":
    unittest.main()
