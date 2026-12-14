"""Browser-level microphone-to-case test using a test-only local STT adapter.

The browser uses Chromium's fake microphone device. No real recording leaves the
test process and no commercial speech provider or credentials are required.
"""
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]
TRANSCRIPT = (
    "I used Zomato and did not get my ₹850 refund back. "
    "My order number 482719 is affected."
)


class VoiceIntakeBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data_dir = tempfile.TemporaryDirectory(prefix="bolke-voice-browser-")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            cls.port = sock.getsockname()[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        env = os.environ.copy()
        env.update({
            "BOLKE_ENV": "test",
            "BOLKE_DATA_DIR": cls.data_dir.name,
            "BOLKE_TEST_STT_TRANSCRIPT": TRANSCRIPT,
            "BOLKE_AUTH_REQUIRED": "false",
            "PYTHONPATH": str(ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
        })
        cls.server = subprocess.Popen(
            [
                sys.executable, "-m", "uvicorn", "backend.main:app",
                "--host", "127.0.0.1", "--port", str(cls.port), "--log-level", "warning",
            ],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 35
        while time.time() < deadline:
            if cls.server.poll() is not None:
                raise RuntimeError("Test server exited before becoming ready.")
            try:
                with urlopen(cls.base_url + "/api/health", timeout=2) as response:
                    if response.status == 200:
                        break
            except Exception:
                time.sleep(0.35)
        else:
            cls.server.terminate()
            raise RuntimeError("Test server did not become ready.")

        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(
            headless=True,
            args=[
                "--use-fake-device-for-media-stream",
                "--use-fake-ui-for-media-stream",
                "--autoplay-policy=no-user-gesture-required",
            ],
        )

    @classmethod
    def tearDownClass(cls):
        try:
            cls.browser.close()
            cls.playwright.stop()
        except Exception:
            pass
        if cls.server.poll() is None:
            cls.server.terminate()
            try:
                cls.server.wait(timeout=8)
            except subprocess.TimeoutExpired:
                cls.server.kill()
        cls.data_dir.cleanup()

    def test_browser_records_confirms_and_saves_case(self):
        context = self.browser.new_context(permissions=["microphone"])
        page = context.new_page()
        page.set_default_timeout(18000)
        try:
            page.goto(self.base_url, wait_until="domcontentloaded")
            # Start from the public home page through its real issue-selection control.
            page.locator('[data-start-issue="Refund not received"]').first.click()
            page.locator("#recordButton").wait_for(state="visible")
            page.wait_for_function(
                "() => document.querySelector('#recordButton') && !document.querySelector('#recordButton').disabled",
                timeout=12000,
            )

            # Use an actual browser MediaStream from Chromium's fake audio device.
            page.locator("#recordButton").click()
            page.wait_for_function(
                "() => document.querySelector('#recordLabel')?.textContent.includes('Stop')",
                timeout=8000,
            )
            page.wait_for_timeout(1500)
            page.locator("#recordButton").click()

            page.wait_for_function(
                "() => { const p=document.querySelector('#voiceConfirmationPanel'); "
                "return p && !p.hidden && p.querySelectorAll('[data-confirm-voice-slot]').length >= 2; }",
                timeout=20000,
            )

            # Confirm every read-back through real DOM button clicks.
            for _ in range(5):
                count = page.locator("#voiceConfirmationPanel [data-confirm-voice-slot]").count()
                if count == 0:
                    break
                page.locator("#voiceConfirmationPanel [data-confirm-voice-slot]").first.click()
                page.wait_for_function(
                    "(previous) => { const p=document.querySelector('#voiceConfirmationPanel'); "
                    "return p && (p.innerText.includes('Confirmation complete') || "
                    "p.querySelectorAll('[data-confirm-voice-slot]').length < previous); }",
                    arg=count,
                    timeout=10000,
                )

            page.get_by_text("Confirmation complete").wait_for(timeout=10000)
            page.locator("#intakeNextButton").click()
            page.locator("#amount").fill("850")
            page.locator("#merchant").fill("Zomato")
            page.locator("#safeDataCheck").check()
            page.locator("#createCaseButton").wait_for(state="visible")
            page.locator("#createCaseButton").click()

            page.wait_for_function(
                "() => document.querySelector('#toast')?.textContent.includes('created')",
                timeout=20000,
            )
            response = page.request.get(self.base_url + "/api/cases")
            self.assertEqual(response.status, 200)
            saved = response.json()
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0]["amount"], 850)
            self.assertIn("Zomato", saved[0]["merchant"])
            detail_response = page.request.get(
                self.base_url + "/api/cases/" + saved[0]["case_id"]
            )
            self.assertEqual(detail_response.status, 200)
            detail = detail_response.json()
            self.assertIn("482719", detail["description"])
        finally:
            context.close()


if __name__ == "__main__":
    unittest.main()
