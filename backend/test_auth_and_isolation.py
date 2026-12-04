import io
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import status
from fastapi.testclient import TestClient

from app.main import app
from app.services import auth_service, media_service, qa_history_service, registry_service


class TestAuthAndUserIsolation(unittest.TestCase):
    """
    End-to-end tests for public dashboard overview, authentication lifecycle
    (signup, login, logout, /me), HTTP 401 enforcement, per-user recording/transcript/
    Q&A isolation, Chroma retrieval scoping, and safe migration of legacy records.
    """

    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="echotrace_auth_iso_")
        self.tmp_path = Path(self.tmp_dir)
        self.db_path = self.tmp_path / "registry.sqlite3"
        self.upload_dir = self.tmp_path / "uploads"
        self.upload_dir.mkdir(parents=True, exist_ok=True)

        registry_service.init_registry(self.db_path)
        auth_service.init_auth_tables(self.db_path)
        media_service.init_recordings_table(self.db_path)
        qa_history_service.init_qa_history_table(self.db_path)

        app.dependency_overrides.clear()
        self.patchers = [
            patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
            patch("app.services.media_service.UPLOAD_DIR", self.upload_dir),
            patch("app.api.media.ingest_recording", return_value={"status": "success"}),
        ]
        for p in self.patchers:
            p.start()

        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()
        for p in reversed(self.patchers):
            p.stop()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _signup(self, name: str, email: str, password: str = "StrongPass123!"):
        client = TestClient(app)
        res = client.post(
            "/api/auth/signup",
            json={"name": name, "email": email, "password": password},
        )
        return client, res

    def test_1_public_overview_accessible_without_login_and_exposes_no_private_data(self):
        # Seed private data belonging to a user and legacy data
        _, signup_res = self._signup("Alice", "alice@example.com")
        self.assertEqual(signup_res.status_code, status.HTTP_201_CREATED)
        alice_id = signup_res.json()["user"]["id"]

        media_service.upsert_recording_meta(
            recording_id="rec-secret-alice",
            original_filename="super_secret_board_meeting.mp4",
            status="ready",
            owner_user_id=alice_id,
            db_path=self.db_path,
        )

        # Unauthenticated visitor hits public endpoints
        anon = TestClient(app)
        home_res = anon.get("/")
        self.assertEqual(home_res.status_code, status.HTTP_200_OK)

        pub_res = anon.get("/api/public/overview")
        self.assertEqual(pub_res.status_code, status.HTTP_200_OK)
        pub_data = pub_res.json()
        self.assertTrue(pub_data["is_demo"])
        self.assertTrue(pub_data["demo_recording"]["is_demo"])
        self.assertNotIn("super_secret_board_meeting", pub_res.text)
        self.assertNotIn("rec-secret-alice", pub_res.text)
        self.assertNotIn("alice@example.com", pub_res.text)

    def test_2_3_4_5_unauthenticated_requests_rejected_with_401(self):
        anon = TestClient(app)
        audio = io.BytesIO(b"ID3\x03\x00\x00\x00" + b"\x00" * 50)

        # Upload media blocked -> 401
        r_up = anon.post("/media/upload", files={"file": ("clip.mp3", audio, "audio/mpeg")})
        self.assertEqual(r_up.status_code, status.HTTP_401_UNAUTHORIZED)

        # URL preview and URL ingest blocked -> 401
        r_prev = anon.post("/media/url/preview", json={"url": "https://example.com/v.mp4"})
        self.assertEqual(r_prev.status_code, status.HTTP_401_UNAUTHORIZED)
        r_url = anon.post("/media/url", json={"url": "https://example.com/v.mp4"})
        self.assertEqual(r_url.status_code, status.HTTP_401_UNAUTHORIZED)

        # Private list, status, transcript, stream, delete, RAG, Q&A history blocked -> 401
        self.assertEqual(anon.get("/media/recordings").status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(anon.get("/media/any-id/status").status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(anon.get("/media/any-id/transcript").status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(anon.get("/media/stream/any-id").status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(anon.delete("/media/any-id").status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(anon.post("/api/rag/ask", json={"query": "hello"}).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(anon.get("/api/rag/history/any-id").status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(anon.delete("/api/rag/history/recording/any-id").status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(anon.delete("/api/rag/history/qa-123").status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(anon.get("/api/auth/me").status_code, status.HTTP_401_UNAUTHORIZED)

    def test_6_7_8_user_isolation_across_recordings_transcripts_rag_and_qa_history(self):
        client_a, res_a = self._signup("User Alpha", "alpha@example.com")
        client_b, res_b = self._signup("User Beta", "beta@example.com")
        self.assertEqual(res_a.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res_b.status_code, status.HTTP_201_CREATED)

        # User Alpha uploads a recording
        audio = io.BytesIO(b"ID3\x03\x00\x00\x00" + b"\x00" * 120)
        up_res = client_a.post(
            "/media/upload?async_process=false",
            files={"file": ("alpha_notes.mp3", audio, "audio/mpeg")},
        )
        self.assertEqual(up_res.status_code, status.HTTP_201_CREATED)
        rec_a = up_res.json()["recording_id"]

        # User Alpha sees their recording; User Beta sees empty list
        list_a = client_a.get("/media/recordings")
        self.assertEqual(list_a.status_code, status.HTTP_200_OK)
        self.assertEqual([r["recording_id"] for r in list_a.json()], [rec_a])

        list_b = client_b.get("/media/recordings")
        self.assertEqual(list_b.status_code, status.HTTP_200_OK)
        self.assertEqual(list_b.json(), [])

        # User Alpha can ask a question & save Q&A history on rec_a
        with patch("app.routers.rag.answer_query") as mock_answer:
            mock_answer.return_value = {
                "query": "What is in alpha notes?",
                "answer": "Confidential alpha budget details.",
                "has_evidence": True,
                "sources": [
                    {
                        "chunk_id": f"{rec_a}_000000",
                        "recording_id": rec_a,
                        "chunk_index": 0,
                        "start": 0.0,
                        "end": 12.0,
                        "timestamp_range": "00:00–00:12",
                        "text": "Confidential alpha budget details.",
                        "distance": 0.12,
                    }
                ],
            }
            ask_a = client_a.post(
                "/api/rag/ask",
                json={"query": "What is in alpha notes?", "recording_id": rec_a},
            )
            self.assertEqual(ask_a.status_code, status.HTTP_200_OK)
            qa_id = ask_a.json()["history_id"]

        # User Alpha sees their Q&A history
        hist_a = client_a.get(f"/api/rag/history/{rec_a}")
        self.assertEqual(hist_a.status_code, status.HTTP_200_OK)
        self.assertEqual(hist_a.json()["total"], 1)

        # User Beta is strictly blocked (HTTP 403) from ALL of User Alpha's resources
        self.assertEqual(client_b.get(f"/media/{rec_a}/status").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(client_b.get(f"/media/{rec_a}/transcript").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(client_b.get(f"/media/stream/{rec_a}").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(client_b.delete(f"/media/{rec_a}").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            client_b.post("/api/rag/ask", json={"query": "Leak?", "recording_id": rec_a}).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(client_b.get(f"/api/rag/history/{rec_a}").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(client_b.delete(f"/api/rag/history/recording/{rec_a}").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(client_b.delete(f"/api/rag/history/{qa_id}").status_code, status.HTTP_403_FORBIDDEN)

        # Global RAG search for User Beta scopes allowed_recording_ids strictly to []
        with patch("app.routers.rag.answer_query") as mock_global_answer:
            mock_global_answer.return_value = {
                "query": "Alpha?",
                "answer": "No evidence",
                "has_evidence": False,
                "sources": [],
            }
            client_b.post("/api/rag/ask", json={"query": "Alpha?"})
            self.assertEqual(mock_global_answer.call_args.kwargs["allowed_recording_ids"], [])

    def test_legacy_records_preserved_on_migration_and_never_exposed_to_new_users(self):
        # Simulate pre-auth legacy SQLite table without owner_user_id column
        legacy_db = self.tmp_path / "legacy_migration.sqlite3"
        conn = sqlite3.connect(str(legacy_db))
        conn.execute(
            """
            CREATE TABLE recordings_meta (
                recording_id TEXT PRIMARY KEY,
                original_filename TEXT NOT NULL,
                saved_filename TEXT NOT NULL,
                media_type TEXT NOT NULL,
                file_size INTEGER NOT NULL,
                status TEXT NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );
            """
        )
        conn.execute(
            """
            INSERT INTO recordings_meta VALUES (
                'legacy-rec-1', 'old_video.mp4', 'legacy-rec-1.mp4', 'video', 4096, 'ready', 10.0, 10.0
            );
            """
        )
        conn.commit()
        conn.close()

        # Run migration idempotently
        media_service.init_recordings_table(legacy_db)

        # Legacy record is still intact in DB (not deleted)
        preserved = media_service.get_recording_meta("legacy-rec-1", db_path=legacy_db)
        self.assertIsNotNone(preserved)
        self.assertIsNone(preserved["owner_user_id"])

        # Newly registered user listing does NOT see legacy record
        session = auth_service.signup_user("New User", "new@example.com", "StrongPass123!", db_path=legacy_db)
        user_recordings = media_service.list_recordings_meta(
            owner_user_id=session["user"]["id"],
            db_path=legacy_db,
        )
        self.assertEqual(user_recordings, [])

    def test_9_10_login_logout_session_revocation_and_public_dashboard_after_logout(self):
        client, signup_res = self._signup("Bob", "bob@example.com", "MySecretPw99")
        self.assertEqual(signup_res.status_code, status.HTTP_201_CREATED)

        # Duplicate email rejected cleanly with 409
        _, dup_res = self._signup("Bob 2", "BOB@example.com", "AnotherPass99")
        self.assertEqual(dup_res.status_code, status.HTTP_409_CONFLICT)

        # Authenticated /me succeeds
        me_res = client.get("/api/auth/me")
        self.assertEqual(me_res.status_code, status.HTTP_200_OK)
        self.assertEqual(me_res.json()["email"], "bob@example.com")

        # Logout revokes session
        out_res = client.post("/api/auth/logout")
        self.assertEqual(out_res.status_code, status.HTTP_200_OK)
        self.assertEqual(client.get("/api/auth/me").status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(client.get("/media/recordings").status_code, status.HTTP_401_UNAUTHORIZED)

        # Public dashboard remains accessible after logout
        pub_after_logout = client.get("/api/public/overview")
        self.assertEqual(pub_after_logout.status_code, status.HTTP_200_OK)

        # Bad password fails; correct password logs back in
        bad_login = client.post(
            "/api/auth/login",
            json={"email": "bob@example.com", "password": "WrongPassword"},
        )
        self.assertEqual(bad_login.status_code, status.HTTP_401_UNAUTHORIZED)

        good_login = client.post(
            "/api/auth/login",
            json={"email": "bob@example.com", "password": "MySecretPw99"},
        )
        self.assertEqual(good_login.status_code, status.HTTP_200_OK)
        self.assertEqual(client.get("/api/auth/me").status_code, status.HTTP_200_OK)

    def test_argon2id_password_hashing_verification_and_storage(self):
        raw_pw = "CorrectHorseBattery9!"
        client, signup_res = self._signup("Argon User", "argon@example.com", raw_pw)
        self.assertEqual(signup_res.status_code, status.HTTP_201_CREATED)

        # Ensure API responses never include password or password_hash
        self.assertNotIn("password_hash", signup_res.text)
        self.assertNotIn(raw_pw, signup_res.text)
        self.assertNotIn("$argon2id$", signup_res.text)
        me_res = client.get("/api/auth/me")
        self.assertNotIn("password_hash", me_res.text)

        # Inspect SQLite column directly to verify Argon2id storage & unique salt
        with registry_service.get_db_connection(self.db_path) as conn:
            row = conn.execute(
                "SELECT password_hash FROM users WHERE email = ?;",
                ("argon@example.com",),
            ).fetchone()
        stored_hash = row["password_hash"]
        self.assertTrue(stored_hash.startswith("$argon2id$"))
        self.assertNotEqual(stored_hash, raw_pw)
        self.assertNotIn(raw_pw, stored_hash)

        # Unique random salt per hash invocation
        second_hash = auth_service.hash_password(raw_pw)
        self.assertTrue(second_hash.startswith("$argon2id$"))
        self.assertNotEqual(stored_hash, second_hash)

        # Successful & failed verifications
        self.assertTrue(auth_service.verify_password(raw_pw, stored_hash))
        self.assertFalse(auth_service.verify_password("WrongPassword9!", stored_hash))

        # Invalid/corrupted/non-Argon2id hashes fail safely without exceptions
        for bad_hash in (
            "",
            None,
            "not-a-hash",
            raw_pw,
            "$argon2i$v=19$m=65536,t=3,p=1$c2FsdA$aGFzaA",
            "$argon2id$corrupted-payload",
            "5e884898da28047151d0e56f8dc6292773603d0d6aabbdd62a11ef721d1542d8",
        ):
            self.assertFalse(auth_service.verify_password(raw_pw, bad_hash))

        # Corrupted DB hash fails login cleanly with 401
        with registry_service.get_db_connection(self.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute(
                "UPDATE users SET password_hash = ? WHERE email = ?;",
                ("$argon2id$malformed", "argon@example.com"),
            )
            conn.execute("COMMIT;")

        corrupt_login = client.post(
            "/api/auth/login",
            json={"email": "argon@example.com", "password": raw_pw},
        )
        self.assertEqual(corrupt_login.status_code, status.HTTP_401_UNAUTHORIZED)

        # Weak/invalid passwords rejected on signup
        for bad_pw in ("short", "        ", "pass\x00word123"):
            with self.subTest(bad_pw=repr(bad_pw)):
                bad_res = client.post(
                    "/api/auth/signup",
                    json={"name": "Weak", "email": "weak@example.com", "password": bad_pw},
                )
                self.assertIn(bad_res.status_code, (status.HTTP_400_BAD_REQUEST, status.HTTP_422_UNPROCESSABLE_ENTITY))

    def test_user_account_and_security_settings_endpoints(self):
        # Unauthenticated calls rejected with 401
        anon = TestClient(app)
        self.assertEqual(anon.patch("/api/auth/me", json={"name": "Nope"}).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(
            anon.post("/api/auth/change-password", json={"current_password": "a", "new_password": "NewPassword!9"}).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.assertEqual(anon.get("/api/auth/sessions/summary").status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(anon.post("/api/auth/logout-other-sessions").status_code, status.HTTP_401_UNAUTHORIZED)

        # Create primary session & a second session for the same user
        c1, signup_res = self._signup("Original Name", "settings.user@example.com", "OldSettingsPw1!")
        self.assertEqual(signup_res.status_code, status.HTTP_201_CREATED)
        token1 = signup_res.json()["access_token"]

        c2 = TestClient(app)
        login_res = c2.post(
            "/api/auth/login",
            json={"email": "settings.user@example.com", "password": "OldSettingsPw1!"},
        )
        self.assertEqual(login_res.status_code, status.HTTP_200_OK)

        # Update display name cleanly
        upd_res = c1.patch("/api/auth/me", json={"name": "Updated Display"})
        self.assertEqual(upd_res.status_code, status.HTTP_200_OK)
        self.assertEqual(upd_res.json()["name"], "Updated Display")
        self.assertEqual(c2.get("/api/auth/me").json()["name"], "Updated Display")

        # Active session summary sees both active sessions
        sum_res = c1.get("/api/auth/sessions/summary")
        self.assertEqual(sum_res.status_code, status.HTTP_200_OK)
        self.assertEqual(sum_res.json()["active_sessions"], 2)

        # Sign out other sessions keeps c1 signed in and revokes c2
        other_res = c1.post(
            "/api/auth/logout-other-sessions",
            headers={"Authorization": f"Bearer {token1}"},
        )
        self.assertEqual(other_res.status_code, status.HTTP_200_OK)
        self.assertEqual(other_res.json()["revoked_count"], 1)
        self.assertEqual(other_res.json()["active_sessions"], 1)
        self.assertEqual(c2.get("/api/auth/me").status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(c1.get("/api/auth/me").status_code, status.HTTP_200_OK)

        # Change password: wrong current rejected, identical rejected, valid rotates session
        bad_pw_res = c1.post(
            "/api/auth/change-password",
            json={"current_password": "WrongPassword1!", "new_password": "NewSettingsPw2!"},
        )
        self.assertEqual(bad_pw_res.status_code, status.HTTP_401_UNAUTHORIZED)

        same_pw_res = c1.post(
            "/api/auth/change-password",
            json={"current_password": "OldSettingsPw1!", "new_password": "OldSettingsPw1!"},
        )
        self.assertEqual(same_pw_res.status_code, status.HTTP_400_BAD_REQUEST)

        ok_pw_res = c1.post(
            "/api/auth/change-password",
            json={"current_password": "OldSettingsPw1!", "new_password": "NewSettingsPw2!"},
        )
        self.assertEqual(ok_pw_res.status_code, status.HTTP_200_OK)
        new_token = ok_pw_res.json()["access_token"]
        self.assertNotEqual(new_token, token1)
        self.assertNotIn("password_hash", ok_pw_res.text)

        # Old bearer token is revoked; new bearer token works; old password fails; new password works
        old_me = TestClient(app).get("/api/auth/me", headers={"Authorization": f"Bearer {token1}"})
        self.assertEqual(old_me.status_code, status.HTTP_401_UNAUTHORIZED)
        new_me = TestClient(app).get("/api/auth/me", headers={"Authorization": f"Bearer {new_token}"})
        self.assertEqual(new_me.status_code, status.HTTP_200_OK)
        self.assertEqual(
            TestClient(app).post("/api/auth/login", json={"email": "settings.user@example.com", "password": "OldSettingsPw1!"}).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.assertEqual(
            TestClient(app).post("/api/auth/login", json={"email": "settings.user@example.com", "password": "NewSettingsPw2!"}).status_code,
            status.HTTP_200_OK,
        )

    def test_production_cors_and_cookie_security_defaults(self):
        import os
        from app import main as app_main
        from app.routers import auth as auth_router

        with patch.dict(
            os.environ,
            {
                "ECHOTRACE_ENV": "production",
                "FRONTEND_BASE_URL": "https://echotrace-app.vercel.app/",
                "CORS_ALLOWED_ORIGINS": "*, https://custom.echotrace.app/",
                "CORS_ALLOW_ORIGIN_REGEX": "",
                "COOKIE_SECURE": "",
                "COOKIE_SAMESITE": "",
            },
            clear=False,
        ):
            origins = app_main.get_allowed_cors_origins()
            self.assertEqual(origins, ["https://custom.echotrace.app", "https://echotrace-app.vercel.app"])
            self.assertNotIn("*", origins)
            self.assertNotIn("http://localhost:5174", origins)
            self.assertIsNone(app_main.get_allowed_origin_regex())
            self.assertEqual(auth_router._cookie_security_kwargs(), {"secure": True, "samesite": "none"})

        # Bare hostname without scheme normalizes safely to https://
        with patch.dict(
            os.environ,
            {
                "ECHOTRACE_ENV": "production",
                "FRONTEND_BASE_URL": "echotrace-bare.vercel.app/",
                "CORS_ALLOWED_ORIGINS": "",
            },
            clear=False,
        ):
            self.assertEqual(app_main.get_allowed_cors_origins(), ["https://echotrace-bare.vercel.app"])

    def test_echotrace_data_dir_resolution_across_services(self):
        import os
        from app.services import audio_service, url_ingestion_service, vector_store_service

        custom_root = Path(self.tmp_dir) / "persistent_mount"
        with patch.dict(os.environ, {"ECHOTRACE_DATA_DIR": str(custom_root)}, clear=False):
            # Temporarily restore unpatched registry/media constants so env-var resolution runs
            with (
                patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", registry_service._INITIAL_REGISTRY_DB_PATH),
                patch("app.services.media_service.UPLOAD_DIR", media_service._INITIAL_UPLOAD_DIR),
                patch("app.services.media_service.PROCESSED_DIR", media_service._INITIAL_PROCESSED_DIR),
            ):
                resolved = registry_service.resolve_data_dir()
                self.assertEqual(resolved, custom_root.resolve())

                db_file = registry_service._resolve_db_path()
                self.assertEqual(db_file, custom_root.resolve() / "registry.sqlite3")
                registry_service.init_registry()
                self.assertTrue(db_file.is_file())

                chroma_dir = vector_store_service.get_chroma_data_dir()
                self.assertEqual(chroma_dir, custom_root.resolve() / "chroma")
                col = vector_store_service.get_vector_collection()
                self.assertIsNotNone(col)
                self.assertTrue(chroma_dir.is_dir())

                self.assertEqual(media_service.get_upload_dir(), custom_root.resolve() / "uploads")
                self.assertEqual(media_service.get_processed_dir(), custom_root.resolve() / "processed")
                self.assertEqual(audio_service.get_processed_dir(), custom_root.resolve() / "processed")
                self.assertEqual(url_ingestion_service.get_upload_dir(), custom_root.resolve() / "uploads")

        # Empty ECHOTRACE_DATA_DIR preserves local <backend>/data default
        with patch.dict(os.environ, {"ECHOTRACE_DATA_DIR": ""}, clear=False):
            self.assertEqual(
                registry_service.resolve_data_dir(),
                (registry_service.BACKEND_DIR / "data").resolve(),
            )

    def test_render_environment_forces_production_cors_and_cookies(self):
        """RENDER=true ensures production cookie security and disables localhost CORS even if ECHOTRACE_ENV was left unset/dev."""
        import os
        from app import main as app_main
        from app.routers import auth as auth_router

        with patch.dict(
            os.environ,
            {
                "RENDER": "true",
                "ECHOTRACE_ENV": "development",
                "ENVIRONMENT": "development",
                "FRONTEND_BASE_URL": "https://echotrace-live.vercel.app",
                "CORS_ALLOWED_ORIGINS": "",
                "CORS_ALLOW_ORIGIN_REGEX": "",
                "CORS_ALLOW_VERCEL_PREVIEWS": "true",
                "COOKIE_SECURE": "",
                "COOKIE_SAMESITE": "",
            },
            clear=False,
        ):
            self.assertTrue(registry_service.is_production_env())
            self.assertEqual(app_main.get_allowed_cors_origins(), ["https://echotrace-live.vercel.app"])
            self.assertEqual(auth_router._cookie_security_kwargs(), {"secure": True, "samesite": "none"})
            self.assertIsNotNone(app_main.get_allowed_origin_regex())


if __name__ == "__main__":
    unittest.main()
