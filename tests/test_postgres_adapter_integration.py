"""Integration tests for the PostgreSQL compatibility facade (CI runs PostgreSQL 17)."""
import os
import unittest
import uuid

from backend.database import connect_database


@unittest.skipUnless(os.getenv("BOLKE_TEST_POSTGRES_URL"), "PostgreSQL CI URL not configured")
class PostgresAdapterIntegrationTests(unittest.TestCase):
    def test_schema_order_qmark_rows_upsert_pragma_and_rollback(self):
        previous_backend = os.environ.get("BOLKE_DATABASE_BACKEND")
        previous_url = os.environ.get("DATABASE_URL")
        schema = "adapter_test_" + uuid.uuid4().hex[:16]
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
            row = con.execute("SELECT child_id, label FROM child_rows WHERE child_id=?", ("c-1",)).fetchone()
            self.assertEqual(row["label"], "first")
            self.assertEqual(row[0], "c-1")
            names = {item["name"] for item in con.execute("PRAGMA table_info(child_rows)").fetchall()}
            self.assertEqual(names, {"child_id", "parent_id", "label"})

            con.execute("BEGIN IMMEDIATE")
            con.execute("INSERT INTO child_rows (child_id, parent_id, label) VALUES (?, ?, ?)", ("c-2", "p-1", "rollback"))
            con.rollback()
            count = con.execute("SELECT COUNT(*) FROM child_rows").fetchone()[0]
            self.assertEqual(count, 1)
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
