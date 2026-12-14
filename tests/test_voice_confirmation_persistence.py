"""Persistence and concurrency tests for encrypted voice confirmation state."""
import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from backend.voice_case_confirmation import VoiceCaseConfirmationService


TRANSCRIPT = "I used Zomato and did not get my ₹850 refund back. My order number 482719 is affected."


class VoiceConfirmationPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="bolke-voice-store-")
        self.previous_data_dir = os.environ.get("BOLKE_DATA_DIR")
        os.environ["BOLKE_DATA_DIR"] = self.temp.name
        self.first = VoiceCaseConfirmationService()
        self.second = VoiceCaseConfirmationService()
        self.owner = "user:test-owner"

    def tearDown(self):
        if self.previous_data_dir is None:
            os.environ.pop("BOLKE_DATA_DIR", None)
        else:
            os.environ["BOLKE_DATA_DIR"] = self.previous_data_dir
        self.temp.cleanup()

    def test_flow_can_move_between_service_instances(self):
        prepared = self.first.prepare(TRANSCRIPT, owner_id=self.owner)
        self.assertTrue(prepared["requires_confirmation"])
        token = ""
        for slot in prepared["slots"]:
            result = self.second.respond(
                prepared["flow_id"], slot["session_id"], confirmed=True, owner_id=self.owner
            )
            if result.get("ready"):
                token = result["confirmation_token"]
        self.assertTrue(token)
        self.assertTrue(
            self.first.verify_and_consume(token, TRANSCRIPT, owner_id=self.owner, form_amount=850)
        )
        self.assertFalse(
            self.second.verify_and_consume(token, TRANSCRIPT, owner_id=self.owner, form_amount=850)
        )

    def test_attestation_consumption_is_atomic_across_instances(self):
        proof = self.first.issue_transcription_attestation(TRANSCRIPT, owner_id=self.owner)

        def consume(service):
            return service.verify_transcription_attestation(
                proof, TRANSCRIPT, owner_id=self.owner, consume=True
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(consume, (self.first, self.second)))
        self.assertEqual(sorted(results), [False, True])

    def test_attestation_is_bound_to_owner_and_exact_transcript(self):
        proof = self.first.issue_transcription_attestation(TRANSCRIPT, owner_id=self.owner)
        self.assertFalse(
            self.second.verify_transcription_attestation(
                proof, TRANSCRIPT, owner_id="user:other", consume=False
            )
        )
        self.assertFalse(
            self.second.verify_transcription_attestation(
                proof, TRANSCRIPT + " edited", owner_id=self.owner, consume=False
            )
        )
        self.assertTrue(
            self.second.verify_transcription_attestation(
                proof, TRANSCRIPT, owner_id=self.owner, consume=True
            )
        )

    def test_case_database_transaction_rolls_back_both_one_time_proofs(self):
        proof = self.first.issue_transcription_attestation(TRANSCRIPT, owner_id=self.owner)
        prepared = self.first.prepare(TRANSCRIPT, owner_id=self.owner)
        confirmation = ""
        for slot in prepared["slots"]:
            result = self.second.respond(
                prepared["flow_id"], slot["session_id"], confirmed=True, owner_id=self.owner
            )
            if result.get("ready"):
                confirmation = result["confirmation_token"]
        self.assertTrue(confirmation)

        connection = sqlite3.connect(self.first._db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("BEGIN IMMEDIATE")
        try:
            self.assertTrue(self.second.verify_and_consume(
                confirmation, TRANSCRIPT, owner_id=self.owner, form_amount=850, connection=connection
            ))
            self.assertTrue(self.second.verify_transcription_attestation(
                proof, TRANSCRIPT, owner_id=self.owner, consume=True, connection=connection
            ))
        finally:
            connection.rollback()
            connection.close()

        # Simulate a case INSERT/COMMIT failure: the same proofs remain available.
        self.assertTrue(self.first.verify_and_consume(
            confirmation, TRANSCRIPT, owner_id=self.owner, form_amount=850
        ))
        self.assertTrue(self.first.verify_transcription_attestation(
            proof, TRANSCRIPT, owner_id=self.owner, consume=True
        ))

    def test_database_path_is_resolved_after_service_construction(self):
        late_dir = tempfile.TemporaryDirectory(prefix="bolke-late-config-")
        previous = os.environ.get("BOLKE_DATA_DIR")
        try:
            service = VoiceCaseConfirmationService()
            os.environ["BOLKE_DATA_DIR"] = late_dir.name
            service.issue_transcription_attestation(TRANSCRIPT, owner_id=self.owner)
            self.assertEqual(
                Path(service._db_path).resolve(),
                (Path(late_dir.name) / "bolkeresolve.sqlite3").resolve(),
            )
        finally:
            if previous is None:
                os.environ.pop("BOLKE_DATA_DIR", None)
            else:
                os.environ["BOLKE_DATA_DIR"] = previous
            late_dir.cleanup()


if __name__ == "__main__":
    unittest.main()
