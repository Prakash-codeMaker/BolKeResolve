"""Regression tests for the live REST speech-to-text adapter contract."""
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

_TEST_DATA = tempfile.TemporaryDirectory(prefix="bolke-voice-stt-")
os.environ["BOLKE_DATA_DIR"] = _TEST_DATA.name

from fastapi.testclient import TestClient  # noqa: E402
from starlette.requests import Request  # noqa: E402
from backend.main import app, _voice_confirmation_owner, voice_case_confirmation_service  # noqa: E402


TRANSCRIPT = "I used Zomato and did not get my ₹850 refund back. My order number 482719 is affected."
GUEST_COOKIE = "unit-test-guest-session-000000000000000000000000"


class VoiceTranscriptionApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app, headers={"user-agent": "stt-contract-test"})
        self.client.cookies.set("bolke_voice_guest", GUEST_COOKIE)

    def test_health_mode_identifies_staging_not_production(self):
        with (
            patch("backend.main.DEPLOYMENT_ENV", "staging"),
            patch("backend.main.AUTH_REQUIRED", True),
        ):
            response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["mode"], "staging-auth-protected")

    def _owner_id(self):
        scope = {
            "type": "http", "http_version": "1.1", "method": "POST", "scheme": "http",
            "path": "/", "raw_path": b"/", "query_string": b"",
            "headers": [
                (b"user-agent", b"stt-contract-test"),
                (b"cookie", f"bolke_voice_guest={GUEST_COOKIE}".encode()),
            ],
            "client": ("testclient", 50000), "server": ("testserver", 80),
        }
        return _voice_confirmation_owner(Request(scope))

    def _mock_client(self, payload, status=200):
        response = MagicMock()
        response.status_code = status
        response.json.return_value = payload
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=None)
        client.post = AsyncMock(return_value=response)
        return client

    def test_prisma_v3_uses_digit_friendly_transcribe_mode_and_issues_attestation(self):
        provider = self._mock_client({
            "success": True,
            "transcript": TRANSCRIPT,
            "detected_language_code": "en-IN",
        })
        with (
            patch("backend.main.check_gnani_key", return_value="test-key"),
            patch("backend.main.httpx.AsyncClient", return_value=provider),
            patch.dict(os.environ, {"GNANI_STT_MODEL": "prisma-v3.0"}),
        ):
            response = self.client.post(
                "/api/voice/transcribe",
                files={"audio_file": ("sample.wav", b"RIFF-test-audio", "audio/wav")},
                data={"language_code": "auto"},
            )

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["transcript"], TRANSCRIPT)
        self.assertTrue(body.get("transcription_attestation"))
        self.assertTrue(voice_case_confirmation_service.verify_transcription_attestation(
            body["transcription_attestation"], TRANSCRIPT,
            owner_id=self._owner_id(), consume=False,
        ))

        call = provider.post.await_args
        self.assertEqual(call.args[0], "https://api.vachana.ai/stt/v3")
        sent = call.kwargs
        self.assertEqual(sent["headers"]["X-API-Key-ID"], "test-key")
        self.assertEqual(sent["data"]["model"], "prisma-v3.0")
        self.assertEqual(sent["data"]["language_code"], "indic-auto")
        self.assertEqual(sent["data"]["format"], "transcribe")
        audio = sent["files"]["audio_file"]
        self.assertEqual(audio[0], "sample.wav")
        self.assertEqual(audio[1], b"RIFF-test-audio")

    def test_provider_no_speech_response_does_not_issue_attestation(self):
        provider = self._mock_client({
            "success": True,
            "transcript": "",
            "detected_language_code": "hi-IN",
        })
        with (
            patch("backend.main.check_gnani_key", return_value="test-key"),
            patch("backend.main.httpx.AsyncClient", return_value=provider),
        ):
            response = self.client.post(
                "/api/voice/transcribe",
                files={"audio_file": ("silence.wav", b"RIFF-silence", "audio/wav")},
                data={"language_code": "hi-IN"},
            )
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("transcription_attestation", response.json())

    def test_provider_credentials_never_appear_in_error_response(self):
        provider = self._mock_client({
            "success": False,
            "error": {"type": "AUTH_ERROR", "message": "Authorization token=secret-provider-key denied"},
        }, status=403)
        with (
            patch("backend.main.check_gnani_key", return_value="test-key"),
            patch("backend.main.httpx.AsyncClient", return_value=provider),
        ):
            response = self.client.post(
                "/api/voice/transcribe",
                files={"audio_file": ("sample.wav", b"RIFF-test-audio", "audio/wav")},
                data={"language_code": "en-IN"},
            )
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("secret-provider-key", response.text)
        self.assertNotIn("test-key", response.text)


if __name__ == "__main__":
    unittest.main()
