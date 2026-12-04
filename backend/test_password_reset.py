import hashlib
import io
import logging
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import status
from fastapi.testclient import TestClient

from app.main import app
from app.routers.auth import reset_auth_rate_limiters
from app.services import auth_service, email_service, registry_service


class TestPasswordResetFlow(unittest.TestCase):
    """End-to-end and security tests for Forgot Password & Reset Password."""

    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="echotrace_pwd_reset_")
        self.db_path = Path(self.tmp_dir) / "registry.sqlite3"
        registry_service.init_registry(self.db_path)
        auth_service.init_auth_tables(self.db_path)
        reset_auth_rate_limiters()
        app.dependency_overrides.clear()

        self.db_patcher = patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path)
        self.db_patcher.start()
        self.client = TestClient(app)

        self.user_email = "alice.reset@example.com"
        self.old_password = "OldPassword123!"
        self.new_password = "NewStrongPassword456!"

        signup_res = self.client.post(
            "/api/auth/signup",
            json={"name": "Alice Reset", "email": self.user_email, "password": self.old_password},
        )
        self.assertEqual(signup_res.status_code, status.HTTP_201_CREATED)
        self.initial_token = signup_res.json()["access_token"]
        self.user_id = signup_res.json()["user"]["id"]

    def tearDown(self):
        app.dependency_overrides.clear()
        reset_auth_rate_limiters()
        self.db_patcher.stop()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_existing_and_unknown_email_return_identical_generic_response(self):
        captured = {}

        def fake_send(**kwargs):
            captured["kwargs"] = kwargs
            return {"sent": True, "provider": "mock", "dev_reset_url": None}

        with patch("app.routers.auth.send_password_reset_email", side_effect=fake_send) as mock_send:
            existing_res = self.client.post(
                "/api/auth/forgot-password",
                json={"email": self.user_email},
            )
            self.assertEqual(existing_res.status_code, status.HTTP_200_OK)
            self.assertEqual(mock_send.call_count, 1)

            mock_send.reset_mock()
            unknown_res = self.client.post(
                "/api/auth/forgot-password",
                json={"email": "nobody@example.com"},
            )
            self.assertEqual(unknown_res.status_code, status.HTTP_200_OK)
            mock_send.assert_not_called()

        self.assertEqual(existing_res.json(), unknown_res.json())
        self.assertEqual(
            existing_res.json()["message"],
            "If an account exists with this email, you will receive password reset instructions.",
        )
        self.assertIsNone(existing_res.json()["dev_reset_url"])

    def test_token_hash_stored_in_sqlite_not_raw_token(self):
        issued = {}

        def fake_send(**kwargs):
            issued["raw_token"] = kwargs["raw_token"]
            return {"sent": True, "provider": "mock", "dev_reset_url": None}

        with patch("app.routers.auth.send_password_reset_email", side_effect=fake_send):
            res = self.client.post(
                "/api/auth/forgot-password",
                json={"email": self.user_email},
            )
            self.assertEqual(res.status_code, status.HTTP_200_OK)

        raw_token = issued["raw_token"]
        expected_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

        with registry_service.get_db_connection(self.db_path) as conn:
            rows = conn.execute(
                "SELECT id, user_id, token_hash, used, expires_at FROM password_reset_tokens WHERE user_id = ?;",
                (self.user_id,),
            ).fetchall()

        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["token_hash"], expected_hash)
        self.assertNotEqual(row["token_hash"], raw_token)
        self.assertEqual(row["used"], 0)
        self.assertGreater(row["expires_at"], time.time())

    def test_new_reset_request_invalidates_previous_unused_token(self):
        tokens = []

        def fake_send(**kwargs):
            tokens.append(kwargs["raw_token"])
            return {"sent": True, "provider": "mock", "dev_reset_url": None}

        with patch("app.routers.auth.send_password_reset_email", side_effect=fake_send):
            self.client.post("/api/auth/forgot-password", json={"email": self.user_email})
            self.client.post("/api/auth/forgot-password", json={"email": self.user_email})

        self.assertEqual(len(tokens), 2)
        first_token, second_token = tokens[0], tokens[1]
        self.assertNotEqual(first_token, second_token)

        # First token must be rejected
        verify_first = self.client.get("/api/auth/verify-reset-token", params={"token": first_token})
        self.assertEqual(verify_first.status_code, status.HTTP_400_BAD_REQUEST)

        # Second token remains valid
        verify_second = self.client.get("/api/auth/verify-reset-token", params={"token": second_token})
        self.assertEqual(verify_second.status_code, status.HTTP_200_OK)
        self.assertTrue(verify_second.json()["valid"])

    def test_successful_reset_argon2id_session_revocation_and_reuse_rejected(self):
        captured = {}

        def fake_send(**kwargs):
            captured["raw_token"] = kwargs["raw_token"]
            return {"sent": True, "provider": "mock", "dev_reset_url": None}

        # Active initial session works before reset
        me_before = self.client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {self.initial_token}"},
        )
        self.assertEqual(me_before.status_code, status.HTTP_200_OK)

        with patch("app.routers.auth.send_password_reset_email", side_effect=fake_send):
            self.client.post("/api/auth/forgot-password", json={"email": self.user_email})
        raw_token = captured["raw_token"]

        # Verify endpoint accepts valid token
        verify_res = self.client.get("/api/auth/verify-reset-token", params={"token": raw_token})
        self.assertEqual(verify_res.status_code, status.HTTP_200_OK)
        self.assertTrue(verify_res.json()["valid"])

        # Complete reset
        reset_res = self.client.post(
            "/api/auth/reset-password",
            json={"token": raw_token, "new_password": self.new_password},
        )
        self.assertEqual(reset_res.status_code, status.HTTP_200_OK)
        self.assertTrue(reset_res.json()["success"])

        # Stored password hash updated with Argon2id
        with registry_service.get_db_connection(self.db_path) as conn:
            user_row = conn.execute(
                "SELECT password_hash FROM users WHERE id = ?;",
                (self.user_id,),
            ).fetchone()
        self.assertTrue(user_row["password_hash"].startswith("$argon2id$"))
        self.assertTrue(auth_service.verify_password(self.new_password, user_row["password_hash"]))
        self.assertFalse(auth_service.verify_password(self.old_password, user_row["password_hash"]))

        # Previous session invalidated immediately
        me_after = self.client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {self.initial_token}"},
        )
        self.assertEqual(me_after.status_code, status.HTTP_401_UNAUTHORIZED)

        # Old password rejected, new password accepted
        old_login = self.client.post(
            "/api/auth/login",
            json={"email": self.user_email, "password": self.old_password},
        )
        self.assertEqual(old_login.status_code, status.HTTP_401_UNAUTHORIZED)

        new_login = self.client.post(
            "/api/auth/login",
            json={"email": self.user_email, "password": self.new_password},
        )
        self.assertEqual(new_login.status_code, status.HTTP_200_OK)

        # Reused token rejected on both verify and reset endpoints
        reverify = self.client.get("/api/auth/verify-reset-token", params={"token": raw_token})
        self.assertEqual(reverify.status_code, status.HTTP_400_BAD_REQUEST)

        reuse_res = self.client.post(
            "/api/auth/reset-password",
            json={"token": raw_token, "new_password": "AnotherPassword789!"},
        )
        self.assertEqual(reuse_res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_wrong_and_expired_tokens_rejected(self):
        # Wrong/random token fails safely
        wrong_token = "invalid-reset-token-that-does-not-exist-123456"
        self.assertEqual(
            self.client.get("/api/auth/verify-reset-token", params={"token": wrong_token}).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            self.client.post(
                "/api/auth/reset-password",
                json={"token": wrong_token, "new_password": self.new_password},
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Force an expired token in SQLite
        captured = {}
        with patch(
            "app.routers.auth.send_password_reset_email",
            side_effect=lambda **kw: captured.setdefault("raw_token", kw["raw_token"]) or {"sent": True},
        ):
            self.client.post("/api/auth/forgot-password", json={"email": self.user_email})

        raw_token = captured["raw_token"]
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        with registry_service.get_db_connection(self.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute(
                "UPDATE password_reset_tokens SET expires_at = ? WHERE token_hash = ?;",
                (time.time() - 60, token_hash),
            )
            conn.execute("COMMIT;")

        self.assertEqual(
            self.client.get("/api/auth/verify-reset-token", params={"token": raw_token}).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        expired_reset = self.client.post(
            "/api/auth/reset-password",
            json={"token": raw_token, "new_password": self.new_password},
        )
        self.assertEqual(expired_reset.status_code, status.HTTP_400_BAD_REQUEST)

        # Old password must remain unchanged
        self.assertEqual(
            self.client.post(
                "/api/auth/login",
                json={"email": self.user_email, "password": self.old_password},
            ).status_code,
            status.HTTP_200_OK,
        )

    def test_rate_limiting_production_guard_and_no_secret_logging(self):
        # Capture all logs from app namespace during full reset cycle
        log_stream = io.StringIO()
        handler = logging.StreamHandler(log_stream)
        app_logger = logging.getLogger("app")
        old_level = app_logger.level
        app_logger.setLevel(logging.DEBUG)
        app_logger.addHandler(handler)

        issued_tokens = []
        try:
            with patch(
                "app.routers.auth.send_password_reset_email",
                side_effect=lambda **kw: issued_tokens.append(kw["raw_token"]) or {"sent": True},
            ):
                # 5 requests allowed per email within 15m window; 6th triggers HTTP 429
                for _ in range(5):
                    r = self.client.post("/api/auth/forgot-password", json={"email": self.user_email})
                    self.assertEqual(r.status_code, status.HTTP_200_OK)

                rate_limited = self.client.post(
                    "/api/auth/forgot-password",
                    json={"email": self.user_email},
                )
                self.assertEqual(rate_limited.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

            # Reset with last token
            last_token = issued_tokens[-1]
            self.client.post(
                "/api/auth/reset-password",
                json={"token": last_token, "new_password": self.new_password},
            )
        finally:
            app_logger.removeHandler(handler)
            app_logger.setLevel(old_level)

        log_output = log_stream.getvalue()
        for tok in issued_tokens:
            self.assertNotIn(tok, log_output)
        self.assertNotIn(self.old_password, log_output)
        self.assertNotIn(self.new_password, log_output)

        # Verify production mode NEVER returns dev_reset_url even if ALLOW_DEV_RESET_PREVIEW=true
        with patch.dict(
            os.environ,
            {
                "ECHOTRACE_ENV": "production",
                "ALLOW_DEV_RESET_PREVIEW": "true",
                "RESEND_API_KEY": "",
                "SMTP_HOST": "",
            },
            clear=False,
        ):
            with self.assertRaises(RuntimeError):
                email_service.send_password_reset_email(
                    to_email=self.user_email,
                    recipient_name="Alice Reset",
                    raw_token="sample-secret-token-value-12345",
                )


class TestEmailServiceResend(unittest.TestCase):
    """Focused unit tests for email_service Resend diagnostics, error handling, and secret safety."""

    def test_missing_api_key_detected_without_raising_in_dev(self):
        with patch.dict(
            os.environ,
            {
                "ECHOTRACE_ENV": "development",
                "ENVIRONMENT": "development",
                "RESEND_API_KEY": "",
                "SMTP_HOST": "",
                "EMAIL_FROM": "",
                "ALLOW_DEV_RESET_PREVIEW": "false",
            },
            clear=False,
        ):
            with self.assertLogs("app.services.email_service", level="INFO") as logs:
                res = email_service.send_password_reset_email(
                    to_email="user@gmail.com",
                    recipient_name="Test User",
                    raw_token="secret-reset-tok-abc999",
                )
        self.assertFalse(res["sent"])
        self.assertEqual(res["provider"], "unconfigured")
        joined = "\n".join(logs.output)
        self.assertIn("resend_api_key_configured=no", joined)
        self.assertNotIn("secret-reset-tok-abc999", joined)

    def test_resend_config_and_successful_delivery_logs_safely(self):
        fake_key = "re_test_key_never_log_me_12345"
        raw_tok = "tok_secret_value_never_log_67890"
        mock_resp = type(
            "Resp",
            (),
            {"status_code": 200, "json": staticmethod(lambda: {"id": "email_123"}), "text": "{}"},
        )()

        with patch.dict(
            os.environ,
            {
                "ECHOTRACE_ENV": "development",
                "RESEND_API_KEY": fake_key,
                "EMAIL_FROM": "EchoTrace <onboarding@resend.dev>",
                "FRONTEND_BASE_URL": "http://localhost:5174",
            },
            clear=False,
        ), patch("app.services.email_service.httpx.post", return_value=mock_resp) as mock_post:
            with self.assertLogs("app.services.email_service", level="INFO") as logs:
                res = email_service.send_password_reset_email(
                    to_email="user@gmail.com",
                    recipient_name="Alice",
                    raw_token=raw_tok,
                )

        self.assertTrue(res["sent"])
        self.assertEqual(res["provider"], "resend")
        self.assertEqual(res["status_code"], 200)
        self.assertEqual(res["message_id"], "email_123")

        call_kwargs = mock_post.call_args
        self.assertEqual(call_kwargs.args[0], "https://api.resend.com/emails")
        self.assertEqual(call_kwargs.kwargs["headers"]["Authorization"], f"Bearer {fake_key}")
        payload = call_kwargs.kwargs["json"]
        self.assertEqual(payload["from"], "EchoTrace <onboarding@resend.dev>")
        self.assertEqual(payload["to"], ["user@gmail.com"])
        self.assertEqual(payload["subject"], "Reset your EchoTrace password")
        self.assertIn(f"http://localhost:5174/reset-password?token={raw_tok}", payload["html"])
        self.assertIn(f"http://localhost:5174/reset-password?token={raw_tok}", payload["text"])

        joined = "\n".join(logs.output)
        self.assertIn("provider=resend", joined)
        self.assertIn("resend_api_key_configured=yes", joined)
        self.assertIn("email_from_configured=yes", joined)
        self.assertIn("recipient_domain=gmail.com", joined)
        self.assertIn("delivery succeeded via Resend", joined)
        self.assertIn("status=200", joined)
        self.assertNotIn("user@gmail.com", joined)
        self.assertNotIn(raw_tok, joined)
        self.assertNotIn(fake_key, joined)

    def test_placeholder_example_domain_and_resend_failure_produce_useful_errors(self):
        fake_key = "re_test_key_never_log_me_999"
        raw_tok = "tok_secret_value_never_log_11111"

        # Placeholder domain rejected cleanly before calling Resend
        with patch.dict(
            os.environ,
            {
                "ECHOTRACE_ENV": "development",
                "RESEND_API_KEY": fake_key,
                "EMAIL_FROM": "EchoTrace <no-reply@echotrace.example.com>",
            },
            clear=False,
        ):
            with self.assertRaises(RuntimeError) as ctx:
                email_service.send_password_reset_email(
                    to_email="user@gmail.com",
                    recipient_name="Alice",
                    raw_token=raw_tok,
                )
            self.assertIn("unverified placeholder domain", str(ctx.exception))

        # Resend HTTP 403 error surfaces useful message and logs status without exposing secrets
        fail_resp = type(
            "Resp",
            (),
            {
                "status_code": 403,
                "json": staticmethod(
                    lambda: {
                        "name": "validation_error",
                        "message": "You can only send testing emails to your own email address.",
                    }
                ),
                "text": "validation_error",
            },
        )()

        with patch.dict(
            os.environ,
            {
                "ECHOTRACE_ENV": "development",
                "RESEND_API_KEY": fake_key,
                "EMAIL_FROM": "EchoTrace <onboarding@resend.dev>",
            },
            clear=False,
        ), patch("app.services.email_service.httpx.post", return_value=fail_resp):
            with self.assertLogs("app.services.email_service", level="ERROR") as logs:
                with self.assertRaises(RuntimeError) as fail_ctx:
                    email_service.send_password_reset_email(
                        to_email="other@gmail.com",
                        recipient_name="Other",
                        raw_token=raw_tok,
                    )

        self.assertIn("HTTP 403", str(fail_ctx.exception))
        self.assertIn("You can only send testing emails to your own email address", str(fail_ctx.exception))
        joined = "\n".join(logs.output)
        self.assertIn("HTTP 403", joined)
        self.assertNotIn(raw_tok, joined)
        self.assertNotIn(fake_key, joined)

    def test_production_reset_link_rejects_localhost_and_uses_https_domain(self):
        for bad_url in ("", "http://localhost:5174", "http://127.0.0.1:5174", "http://echotrace.vercel.app"):
            with patch.dict(
                os.environ,
                {"ECHOTRACE_ENV": "production", "FRONTEND_BASE_URL": bad_url},
                clear=False,
            ):
                with self.assertRaises(RuntimeError):
                    email_service.get_frontend_base_url()

        with patch.dict(
            os.environ,
            {"ECHOTRACE_ENV": "production", "FRONTEND_BASE_URL": "https://echotrace.vercel.app/"},
            clear=False,
        ):
            self.assertEqual(
                email_service.build_reset_link("tok123"),
                "https://echotrace.vercel.app/reset-password?token=tok123",
            )


if __name__ == "__main__":
    unittest.main()
