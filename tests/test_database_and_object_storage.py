"""Unit tests for the opt-in PostgreSQL compatibility and evidence storage layers."""
import io
import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from backend.database import HybridRow, _order_schema_statements, split_sql_script, translate_sql, _replace_qmark_placeholders
from backend.object_storage import EvidenceStorage, create_evidence_storage

class _FakeBody(io.BytesIO):
    pass

class _FakeS3:
    def __init__(self): self.objects = {}
    def put_object(self, **kwargs):
        self.objects[(kwargs["Bucket"], kwargs["Key"])] = (kwargs["Body"], kwargs["ContentType"])
    def get_object(self, **kwargs):
        payload, _ = self.objects[(kwargs["Bucket"], kwargs["Key"])]
        return {"Body": _FakeBody(payload)}
    def head_object(self, **kwargs):
        if (kwargs["Bucket"], kwargs["Key"]) not in self.objects:
            error = RuntimeError("missing")
            error.response = {"Error": {"Code": "404"}, "ResponseMetadata": {"HTTPStatusCode": 404}}
            raise error
        return {}
    def delete_object(self, **kwargs):
        self.objects.pop((kwargs["Bucket"], kwargs["Key"]), None)

class DatabaseCompatibilityTests(unittest.TestCase):
    def test_qmark_translation_skips_string_literals_and_comments(self):
        sql = "SELECT '?' AS literal, value FROM records WHERE id=? -- ? ignored\nAND label='it''s ?'"
        self.assertEqual(_replace_qmark_placeholders(sql),
                         "SELECT '?' AS literal, value FROM records WHERE id=%s -- ? ignored\nAND label='it''s ?'")

    def test_insert_or_ignore_maps_to_on_conflict(self):
        self.assertEqual(translate_sql("INSERT OR IGNORE INTO links (id) VALUES (?)"),
                         "INSERT INTO links (id) VALUES (%s) ON CONFLICT DO NOTHING")

    def test_nocase_collation_is_removed_after_app_level_normalization(self):
        self.assertEqual(translate_sql("SELECT * FROM users WHERE email=? COLLATE NOCASE"),
                         "SELECT * FROM users WHERE email=%s")

    def test_begin_immediate_does_not_issue_nested_begin(self):
        self.assertEqual(translate_sql("BEGIN IMMEDIATE"), "SELECT 1")

    def test_schema_is_ordered_by_foreign_key_dependencies(self):
        statements = split_sql_script(
            "CREATE TABLE audit (case_id TEXT REFERENCES cases(case_id));"
            "CREATE INDEX idx_audit ON audit(case_id);"
            "CREATE TABLE cases (case_id TEXT PRIMARY KEY);"
        )
        ordered = _order_schema_statements(statements)
        self.assertIn("CREATE TABLE cases", ordered[0])
        self.assertIn("CREATE TABLE audit", ordered[1])
        self.assertIn("CREATE INDEX", ordered[2])

    def test_sql_script_split_respects_semicolons_inside_quoted_defaults(self):
        statements = split_sql_script(
            "CREATE TABLE notes (value TEXT DEFAULT 'one; two');"
            "CREATE TABLE other (value TEXT);"
        )
        self.assertEqual(len(statements), 2)
        self.assertIn("'one; two'", statements[0])

    def test_hybrid_row_supports_mapping_and_positional_access(self):
        row = HybridRow(("id", "name"), (7, "Prakash"))
        self.assertEqual(row["name"], "Prakash")
        self.assertEqual(row[0], 7)

class EvidenceStorageTests(unittest.TestCase):
    def test_local_storage_round_trip_and_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = EvidenceStorage(tmp)
            store.save("evidence-1.pdf", b"private-pdf", content_type="application/pdf")
            self.assertTrue(store.exists("evidence-1.pdf"))
            self.assertEqual(store.read("evidence-1.pdf"), b"private-pdf")
            store.delete("evidence-1.pdf")
            self.assertFalse(store.exists("evidence-1.pdf"))

    def test_s3_storage_round_trip_and_delete(self):
        client = _FakeS3()
        store = EvidenceStorage("/unused", client=client, bucket="private-evidence")
        store.save("case-1.png", b"image", content_type="image/png")
        self.assertTrue(store.exists("case-1.png"))
        self.assertEqual(store.read("case-1.png"), b"image")
        self.assertEqual(client.objects[("private-evidence", "case-1.png")][1], "image/png")
        store.delete("case-1.png")
        self.assertFalse(store.exists("case-1.png"))

    def test_object_key_path_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = EvidenceStorage(Path(tmp) / "evidence")
            for key in ("../secret", "/absolute", "nested/file", ""):
                with self.subTest(key=key):
                    with self.assertRaises(ValueError):
                        store.save(key, b"unsafe")

    def test_s3_mode_requires_separate_credentials(self):
        keys = ("BOLKE_S3_ENDPOINT_URL", "AWS_ENDPOINT_URL_S3", "BOLKE_S3_BUCKET", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_REGION")
        with patch.dict(os.environ, {"BOLKE_OBJECT_STORAGE_BACKEND": "s3"}, clear=False):
            previous = {key: os.environ.pop(key, None) for key in keys}
            try:
                with self.assertRaises(RuntimeError): create_evidence_storage("/tmp/evidence")
            finally:
                for key, value in previous.items():
                    if value is not None: os.environ[key] = value

    def test_neon_standard_endpoint_variable_is_supported(self):
        from unittest.mock import patch
        fake_client = _FakeS3()
        with patch.dict(os.environ, {
            "BOLKE_OBJECT_STORAGE_BACKEND": "s3",
            "AWS_ENDPOINT_URL_S3": "https://branch.storage.example",
            "BOLKE_S3_BUCKET": "private-evidence",
            "AWS_ACCESS_KEY_ID": "token-id",
            "AWS_SECRET_ACCESS_KEY": "secret-key",
            "AWS_REGION": "ap-southeast-1",
        }, clear=False), patch("boto3.client", return_value=fake_client) as client_factory:
            store = create_evidence_storage("/unused-not-created")
            self.assertEqual(store.backend, "s3")
            self.assertEqual(store.bucket, "private-evidence")
            kwargs = client_factory.call_args.kwargs
            self.assertEqual(kwargs["endpoint_url"], "https://branch.storage.example")
            self.assertEqual(kwargs["region_name"], "ap-southeast-1")
            self.assertEqual(kwargs["config"].s3["addressing_style"], "path")

if __name__ == "__main__":
    unittest.main()
