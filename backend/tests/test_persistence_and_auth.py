import os
import tempfile
import unittest
from unittest.mock import patch, MagicMock
import jwt

from backend.app import create_app
from backend.db import (
    _translate_sql_for_postgres,
    _PostgresCursorWrapper,
    create_notebook,
    create_note,
    is_postgres_active
)
from backend.services.storage_service import persist_image_file


class TestMultiTenantPersistenceAndStorage(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test_auth_persist.db")
        self.upload_dir = os.path.join(self.temp_dir.name, "uploads")
        os.makedirs(self.upload_dir, exist_ok=True)
        self.jwt_secret = "test-super-secret-jwt-key-32-bytes"

        self.app = create_app({
            "TESTING": True,
            "DATABASE_PATH": self.db_path,
            "UPLOAD_FOLDER": self.upload_dir
        })
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _make_token(self, user_id, email="user@example.com"):
        return jwt.encode(
            {"sub": user_id, "email": email, "aud": "authenticated"},
            self.jwt_secret,
            algorithm="HS256"
        )

    def test_user_isolation_for_notebooks_and_notes(self):
        user_a = "11111111-1111-1111-1111-111111111111"
        user_b = "22222222-2222-2222-2222-222222222222"

        with patch.dict(os.environ, {"SUPABASE_JWT_SECRET": self.jwt_secret}):
            token_a = self._make_token(user_a, "mayurmohite0001@gmail.com")
            token_b = self._make_token(user_b, "other@example.com")

            # Seed one public demo notebook
            create_notebook(
                title="Public Demo Notebook",
                subject_tag="Demo",
                is_demo=True,
                db_path=self.db_path
            )

            # User A creates a private notebook and a private note
            res_nb = self.client.post(
                "/api/notebooks",
                json={"title": "Mayur Private Notebook", "subject_tag": "ML"},
                headers={"Authorization": f"Bearer {token_a}"}
            )
            self.assertEqual(res_nb.status_code, 201)
            nb_id = res_nb.get_json()["notebook"]["id"]
            self.assertEqual(res_nb.get_json()["notebook"]["user_id"], user_a)

            res_note = self.client.post(
                "/api/notes",
                json={"title": "Mayur Private Note", "content": "Secret study notes"},
                headers={"Authorization": f"Bearer {token_a}"}
            )
            self.assertEqual(res_note.status_code, 201)
            note_id = res_note.get_json()["note"]["id"]

            # User A sees own notebook + demo notebook
            list_a = self.client.get("/api/notebooks", headers={"Authorization": f"Bearer {token_a}"})
            titles_a = [n["title"] for n in list_a.get_json()["notebooks"]]
            self.assertIn("Mayur Private Notebook", titles_a)
            self.assertIn("Public Demo Notebook", titles_a)

            # User B sees demo notebook, NOT User A's private notebook
            list_b = self.client.get("/api/notebooks", headers={"Authorization": f"Bearer {token_b}"})
            titles_b = [n["title"] for n in list_b.get_json()["notebooks"]]
            self.assertNotIn("Mayur Private Notebook", titles_b)
            self.assertIn("Public Demo Notebook", titles_b)

            # Guest also does not see User A's private notebook or note
            list_guest = self.client.get("/api/notebooks")
            self.assertNotIn("Mayur Private Notebook", [n["title"] for n in list_guest.get_json()["notebooks"]])

            # User B cannot read, export, update, or delete User A's notebook or note
            self.assertEqual(
                self.client.get(f"/api/notebooks/{nb_id}", headers={"Authorization": f"Bearer {token_b}"}).status_code,
                404
            )
            self.assertEqual(
                self.client.get(f"/api/notebooks/{nb_id}/export-pdf", headers={"Authorization": f"Bearer {token_b}"}).status_code,
                404
            )
            self.assertEqual(
                self.client.put(
                    f"/api/notebooks/{nb_id}",
                    json={"title": "Hijacked"},
                    headers={"Authorization": f"Bearer {token_b}"}
                ).status_code,
                404
            )
            self.assertEqual(
                self.client.delete(f"/api/notebooks/{nb_id}", headers={"Authorization": f"Bearer {token_b}"}).status_code,
                404
            )
            self.assertEqual(
                self.client.delete(f"/api/notes/{note_id}", headers={"Authorization": f"Bearer {token_b}"}).status_code,
                404
            )

            # User A's notebook is still intact
            get_a = self.client.get(f"/api/notebooks/{nb_id}", headers={"Authorization": f"Bearer {token_a}"})
            self.assertEqual(get_a.status_code, 200)
            self.assertEqual(get_a.get_json()["notebook"]["title"], "Mayur Private Notebook")

    def test_postgres_sql_translation_and_returning_id(self):
        sql = "SELECT * FROM notes WHERE title LIKE ? AND note = 'what?' ORDER BY id DESC"
        translated = _translate_sql_for_postgres(sql)
        self.assertEqual(
            translated,
            "SELECT * FROM notes WHERE title ILIKE %s AND note = 'what?' ORDER BY id DESC"
        )

        mock_raw_cursor = MagicMock()
        mock_raw_cursor.fetchone.return_value = {"id": 42}
        wrapper = _PostgresCursorWrapper(mock_raw_cursor)
        wrapper.execute("INSERT INTO notebooks (title) VALUES (?)", ("Test",))

        executed_sql, executed_params = mock_raw_cursor.execute.call_args[0]
        self.assertEqual(executed_sql, "INSERT INTO notebooks (title) VALUES (%s) RETURNING id")
        self.assertEqual(executed_params, ("Test",))
        self.assertEqual(wrapper.lastrowid, 42)

    def test_db_target_resolution_respects_testing_sqlite(self):
        with self.app.app_context():
            self.assertFalse(is_postgres_active())
        self.assertTrue(is_postgres_active("postgresql://user:pass@localhost:5432/postgres"))

    def test_storage_service_uploads_when_configured_and_falls_back(self):
        img_path = os.path.join(self.upload_dir, "sample.png")
        with open(img_path, "wb") as fp:
            fp.write(b"fake-png-bytes")

        # Without Supabase Storage env vars -> local URL
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SUPABASE_URL", None)
            os.environ.pop("SUPABASE_SERVICE_ROLE_KEY", None)
            os.environ.pop("SUPABASE_KEY", None)
            self.assertEqual(persist_image_file(img_path, "sample.png", user_id="u1"), "/api/uploads/sample.png")

        # With Supabase Storage env vars -> public Supabase Storage URL
        mock_resp = MagicMock()
        mock_resp.status = 200
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.__exit__.return_value = False

        with patch.dict(os.environ, {
            "SUPABASE_URL": "https://demo.supabase.co",
            "SUPABASE_SERVICE_ROLE_KEY": "service-key",
            "SUPABASE_STORAGE_BUCKET": "note-images"
        }):
            with patch("urllib.request.urlopen", return_value=mock_resp) as mock_open:
                url = persist_image_file(img_path, "sample.png", user_id="user-123")
                self.assertEqual(
                    url,
                    "https://demo.supabase.co/storage/v1/object/public/note-images/user-123/sample.png"
                )
                self.assertTrue(mock_open.called)


if __name__ == "__main__":
    unittest.main()

