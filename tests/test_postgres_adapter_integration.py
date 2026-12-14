"""Integration tests for PostgreSQL compatibility and the complete app schema."""
import os
import subprocess
import sys
import tempfile
import unittest
from cryptography.fernet import Fernet


@unittest.skipUnless(os.getenv("BOLKE_TEST_POSTGRES_URL"), "PostgreSQL CI URL not configured")
class PostgresAdapterIntegrationTests(unittest.TestCase):
    def test_full_application_schema_and_voice_proofs_use_postgres(self):
        with tempfile.TemporaryDirectory(prefix="bolke-pg-app-") as data_dir:
            env = os.environ.copy()
            env.update({
                "BOLKE_DATABASE_BACKEND": "postgres",
                "DATABASE_URL": env["BOLKE_TEST_POSTGRES_URL"],
                "BOLKE_ENV": "test",
                "BOLKE_DATA_DIR": data_dir,
                "BOLKE_VOICE_CONFIRMATION_ENCRYPTION_KEY": Fernet.generate_key().decode("ascii"),
            })
            script = r"""
from backend.main import get_db, init_db, voice_case_confirmation_service
init_db()
with get_db() as con:
    names = {row["table_name"] for row in con.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema=current_schema()"
    ).fetchall()}
    assert {"users", "cases", "evidence", "conversation_turns", "case_fact_ledger"} <= names, names
assert voice_case_confirmation_service.storage_ready()
with get_db() as con:
    names = {row["table_name"] for row in con.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema=current_schema()"
    ).fetchall()}
    assert {"voice_confirmation_flows", "voice_transcription_attestations"} <= names, names
transcript = "I need a refund of rupees 850 for order number 482719."
owner_id = "postgres-integration-owner"
proof = voice_case_confirmation_service.issue_transcription_attestation(transcript, owner_id=owner_id)
with get_db() as con:
    assert voice_case_confirmation_service.verify_transcription_attestation(
        proof, transcript, owner_id=owner_id, consume=True, connection=con
    )
assert not voice_case_confirmation_service.verify_transcription_attestation(
    proof, transcript, owner_id=owner_id, consume=True
)
print("Application schema and atomic voice proof persistence passed on PostgreSQL.")
"""
            result = subprocess.run(
                [sys.executable, "-c", script],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, msg=result.stdout + "\n" + result.stderr)

    def test_schema_order_qmark_rows_upsert_pragma_and_rollback(self):
        from backend.database import connect_database

        previous_backend = os.environ.get("BOLKE_DATABASE_BACKEND")
        previous_url = os.environ.get("DATABASE_URL")
        schema = "adapter_test_" + __import__("uuid").uuid4().hex[:16]
        os.environ["BOLKE_DATABASE_BACKEND"] = "postgres"
        os.environ["DATABASE_URL"] = os.environ["BOLKE_TEST_POSTGRES_URL"]
        con = None
        try:
            con = connect_database(":unused:")
            con.execute(f'CREATE SCHEMA "{schema}"')
            con.commit()
            con.execute(f'SET search_path TO "{schema}"')
            con.commit()
            con.executescript(
                """
                CREATE TABLE child_rows (
                    child_id TEXT PRIMARY KEY,
                    parent_id TEXT NOT NULL REFERENCES parent_rows(parent_id),
                    label TEXT NOT NULL
                );
                CREATE INDEX idx_child_parent ON child_rows(parent_id);
                CREATE TABLE parent_rows (
                    parent_id TEXT PRIMARY KEY,
                    label TEXT NOT NULL
                );
                """
            )
            con.execute("INSERT INTO parent_rows (parent_id, label) VALUES (?, ?)", ("p-1", "parent"))
            con.execute("INSERT OR IGNORE INTO child_rows (child_id, parent_id, label) VALUES (?, ?, ?)", ("c-1", "p-1", "first"))
            con.execute("INSERT OR IGNORE INTO child_rows (child_id, parent_id, label) VALUES (?, ?, ?)", ("c-1", "p-1", "duplicate"))
            con.commit()
            row = con.execute("SELECT child_id, label FROM child_rows WHERE child_id=?", ("c-1",)).fetchone()
            self.assertEqual(row["label"], "first")
            self.assertEqual(row[0], "c-1")
            names = {item["name"] for item in con.execute("PRAGMA table_info(child_rows)").fetchall()}
            self.assertEqual(names, {"child_id", "parent_id", "label"})
            con.execute("BEGIN IMMEDIATE")
            con.execute("INSERT INTO child_rows (child_id, parent_id, label) VALUES (?, ?, ?)", ("c-2", "p-1", "rollback"))
            con.rollback()
            self.assertEqual(con.execute("SELECT COUNT(*) FROM child_rows").fetchone()[0], 1)
            con.commit()
        finally:
            if con is not None:
                try:
                    con.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
                    con.commit()
                finally:
                    con.close()
            if previous_backend is None:
                os.environ.pop("BOLKE_DATABASE_BACKEND", None)
            else:
                os.environ["BOLKE_DATABASE_BACKEND"] = previous_backend
            if previous_url is None:
                os.environ.pop("DATABASE_URL", None)
            else:
                os.environ["DATABASE_URL"] = previous_url


if __name__ == "__main__":
    unittest.main()
