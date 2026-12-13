"""End-to-end tests for voice case read-back and save enforcement."""
import os
import tempfile
import unittest
from pathlib import Path

_TEST_DATA = tempfile.TemporaryDirectory(prefix="bolke-voice-confirm-")
os.environ["BOLKE_DATA_DIR"] = _TEST_DATA.name

from fastapi.testclient import TestClient  # noqa: E402
from backend.main import app  # noqa: E402


TRANSCRIPT = (
    "I used Zomato and did not get my ₹850 refund back. "
    "My order number 482719 is affected."
)


class VoiceCaseConfirmationFlowTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def _prepare_and_confirm(self, transcript=TRANSCRIPT):
        prepared = self.client.post(
            "/api/voice/confirmation/prepare",
            json={"transcript": transcript},
        )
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

    def _case_payload(self, *, transcript=TRANSCRIPT, token="", voice=True):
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

    def test_voice_case_with_numeric_fields_cannot_skip_confirmation(self):
        response = self.client.post("/api/cases", json=self._case_payload())
        self.assertEqual(response.status_code, 409)
        self.assertIn("Confirm the amount", response.json()["detail"])

    def test_confirmation_token_is_bound_to_exact_transcript(self):
        token, _ = self._prepare_and_confirm()
        changed = TRANSCRIPT.replace("482719", "482718")
        response = self.client.post(
            "/api/cases",
            json=self._case_payload(transcript=changed, token=token),
        )
        self.assertEqual(response.status_code, 409)

    def test_rejecting_a_readback_does_not_issue_a_token(self):
        prepared = self.client.post(
            "/api/voice/confirmation/prepare",
            json={"transcript": TRANSCRIPT},
        ).json()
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
        prepared = self.client.post(
            "/api/voice/confirmation/prepare",
            json={"transcript": transcript},
        )
        self.assertEqual(prepared.status_code, 200, prepared.text)
        data = prepared.json()
        prompts = " ".join(slot["prompt"] for slot in data["slots"])
        self.assertIn("4 8 2 7 1 9", prompts)
        self.assertNotIn("472916", prompts)

    def test_typed_case_does_not_claim_to_be_voice_originated(self):
        response = self.client.post(
            "/api/cases",
            json=self._case_payload(voice=False),
        )
        self.assertEqual(response.status_code, 201, response.text)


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


if __name__ == "__main__":
    unittest.main()
