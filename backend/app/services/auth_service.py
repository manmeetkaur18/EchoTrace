"""
Authentication and session management backed by EchoTrace's SQLite database.

Uses Argon2id (`argon2-cffi`) for salted password hashing and SHA-256 hashed
opaque session tokens stored in SQLite for revocable server-side sessions.
"""

import hashlib
import hmac
import logging
import re
import secrets
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional, Union

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.services.registry_service import get_db_connection

logger = logging.getLogger(__name__)

SESSION_TTL_SECONDS = 7 * 24 * 60 * 60  # 7 days
RESET_TOKEN_TTL_SECONDS = 20 * 60  # 20 minutes
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

_PASSWORD_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=2,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)


class EmailAlreadyExistsError(ValueError):
    """Raised when attempting to register with an already-used email address."""


class InvalidCredentialsError(PermissionError):
    """Raised when login credentials are invalid."""


class InvalidResetTokenError(ValueError):
    """Raised when a password reset token is missing, invalid, expired, or reused."""


def normalize_email(email: Any) -> str:
    if not isinstance(email, str):
        raise ValueError("Email must be a string.")
    clean = email.strip().lower()
    if not clean or len(clean) > 254 or not _EMAIL_RE.match(clean):
        raise ValueError("Please enter a valid email address.")
    return clean


def normalize_name(name: Any) -> str:
    if not isinstance(name, str):
        raise ValueError("Name must be a string.")
    clean = " ".join(name.strip().split())
    if len(clean) < 2 or len(clean) > 80:
        raise ValueError("Name must be between 2 and 80 characters.")
    return clean


def validate_password(password: Any) -> str:
    if not isinstance(password, str):
        raise ValueError("Password must be a string.")
    if "\x00" in password:
        raise ValueError("Password contains invalid characters.")
    if not password.strip():
        raise ValueError("Password cannot be empty or whitespace-only.")
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    if len(password) > 128:
        raise ValueError("Password must not exceed 128 characters.")
    return password


def hash_password(password: str) -> str:
    """Hash a password using Argon2id (`$argon2id$...`) via argon2-cffi."""
    clean_pw = validate_password(password)
    return _PASSWORD_HASHER.hash(clean_pw)


def verify_password(password: str, stored_hash: str) -> bool:
    """
    Verify a plaintext password against a stored Argon2id hash using argon2-cffi.
    Safely rejects malformed, invalid, or non-Argon2id hashes without raising.
    """
    if (
        not isinstance(password, str)
        or not password
        or "\x00" in password
        or not isinstance(stored_hash, str)
        or not stored_hash.startswith("$argon2id$")
    ):
        return False
    try:
        return bool(_PASSWORD_HASHER.verify(stored_hash, password))
    except (VerifyMismatchError, VerificationError, InvalidHashError, ValueError, TypeError):
        return False


def _hash_session_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _public_user_dict(row: Any) -> Dict[str, Any]:
    return {
        "id": str(row["id"]),
        "name": str(row["name"]),
        "email": str(row["email"]),
        "created_at": float(row["created_at"]),
    }


def init_auth_tables(db_path: Optional[Union[str, Path]] = None) -> None:
    """Create `users` and `sessions` tables and indexes idempotently."""
    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                """
            )
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email ON users (email);"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions (user_id);"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS password_reset_tokens (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    token_hash TEXT NOT NULL UNIQUE,
                    expires_at REAL NOT NULL,
                    used INTEGER NOT NULL DEFAULT 0,
                    used_at REAL,
                    created_at REAL NOT NULL
                );
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_pwd_reset_user ON password_reset_tokens (user_id);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_pwd_reset_hash ON password_reset_tokens (token_hash);"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise


def _create_session_for_user(
    user_id: str,
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_session_token(raw_token)
    now = time.time()
    expires_at = now + SESSION_TTL_SECONDS

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            # Prune stale expired sessions for cleanliness
            conn.execute(
                "DELETE FROM sessions WHERE expires_at <= ? OR revoked = 1;",
                (now,),
            )
            conn.execute(
                """
                INSERT INTO sessions (token_hash, user_id, created_at, expires_at, revoked)
                VALUES (?, ?, ?, ?, 0);
                """,
                (token_hash, user_id, now, expires_at),
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    return {"access_token": raw_token, "expires_at": expires_at}


def signup_user(
    name: str,
    email: str,
    password: str,
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Register a new user and issue an authenticated session."""
    clean_name = normalize_name(name)
    clean_email = normalize_email(email)
    pw_hash = hash_password(password)
    init_auth_tables(db_path)

    user_id = f"usr-{uuid.uuid4().hex}"
    now = time.time()
    duplicate = False

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            existing = conn.execute(
                "SELECT id FROM users WHERE email = ?;",
                (clean_email,),
            ).fetchone()
            if existing is not None:
                duplicate = True
                conn.execute("ROLLBACK;")
            else:
                conn.execute(
                    """
                    INSERT INTO users (id, name, email, password_hash, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?);
                    """,
                    (user_id, clean_name, clean_email, pw_hash, now, now),
                )
                conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    if duplicate:
        raise EmailAlreadyExistsError("An account with this email already exists.")

    session_info = _create_session_for_user(user_id, db_path=db_path)
    user_dict = {
        "id": user_id,
        "name": clean_name,
        "email": clean_email,
        "created_at": now,
    }
    return {
        "user": user_dict,
        "access_token": session_info["access_token"],
        "token_type": "bearer",
        "expires_at": session_info["expires_at"],
    }


def login_user(
    email: str,
    password: str,
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Authenticate an existing user and issue a new session."""
    try:
        clean_email = normalize_email(email)
    except ValueError as err:
        raise InvalidCredentialsError("Invalid email or password.") from err

    if not isinstance(password, str) or not password:
        raise InvalidCredentialsError("Invalid email or password.")

    init_auth_tables(db_path)

    row = None
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            "SELECT id, name, email, password_hash, created_at FROM users WHERE email = ?;",
            (clean_email,),
        ).fetchone()

    if row is None or not verify_password(password, row["password_hash"]):
        raise InvalidCredentialsError("Invalid email or password.")

    # Upgrade stored hash in place if Argon2id parameters were tightened
    try:
        if _PASSWORD_HASHER.check_needs_rehash(row["password_hash"]):
            new_hash = hash_password(password)
            with get_db_connection(db_path) as conn:
                conn.execute("BEGIN IMMEDIATE;")
                try:
                    conn.execute(
                        "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?;",
                        (new_hash, time.time(), row["id"]),
                    )
                    conn.execute("COMMIT;")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK;")
                    raise
    except Exception:
        logger.debug("Skipping Argon2id parameter rehash check cleanly.")

    user_dict = _public_user_dict(row)
    session_info = _create_session_for_user(user_dict["id"], db_path=db_path)
    return {
        "user": user_dict,
        "access_token": session_info["access_token"],
        "token_type": "bearer",
        "expires_at": session_info["expires_at"],
    }


def get_user_by_session_token(
    raw_token: str,
    db_path: Optional[Union[str, Path]] = None,
) -> Optional[Dict[str, Any]]:
    """Validate an active session token and return the authenticated user dict or None."""
    if not isinstance(raw_token, str) or not raw_token.strip():
        return None

    init_auth_tables(db_path)
    token_hash = _hash_session_token(raw_token.strip())
    now = time.time()

    with get_db_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT u.id, u.name, u.email, u.created_at
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ? AND s.revoked = 0 AND s.expires_at > ?;
            """,
            (token_hash, now),
        ).fetchone()

    return _public_user_dict(row) if row is not None else None


def revoke_session_token(
    raw_token: Optional[str],
    db_path: Optional[Union[str, Path]] = None,
) -> bool:
    """Revoke an active session token in SQLite on logout."""
    if not isinstance(raw_token, str) or not raw_token.strip():
        return False

    init_auth_tables(db_path)
    token_hash = _hash_session_token(raw_token.strip())

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            cursor = conn.execute(
                "UPDATE sessions SET revoked = 1 WHERE token_hash = ?;",
                (token_hash,),
            )
            changed = int(cursor.rowcount or 0) > 0
            conn.execute("COMMIT;")
            return changed
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise


def _hash_reset_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_password_reset_token(
    email: str,
    ttl_seconds: int = RESET_TOKEN_TTL_SECONDS,
    db_path: Optional[Union[str, Path]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Create a single-use password reset token for the user matching `email`.
    Returns None silently if the email does not exist (to prevent user enumeration).
    Invalidates all previous unused reset tokens for the user.
    Stores ONLY the SHA-256 hash of the token in SQLite.
    """
    clean_email = normalize_email(email)
    init_auth_tables(db_path)

    with get_db_connection(db_path) as conn:
        user_row = conn.execute(
            "SELECT id, name, email FROM users WHERE email = ?;",
            (clean_email,),
        ).fetchone()

    if user_row is None:
        return None

    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_reset_token(raw_token)
    token_id = f"prt-{uuid.uuid4().hex}"
    now = time.time()
    expires_at = now + max(60, int(ttl_seconds))

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            # Invalidate any previously issued unused tokens for this user
            conn.execute(
                """
                UPDATE password_reset_tokens
                SET used = 1, used_at = ?
                WHERE user_id = ? AND used = 0;
                """,
                (now, user_row["id"]),
            )
            conn.execute(
                """
                INSERT INTO password_reset_tokens (
                    id, user_id, token_hash, expires_at, used, used_at, created_at
                )
                VALUES (?, ?, ?, ?, 0, NULL, ?);
                """,
                (token_id, user_row["id"], token_hash, expires_at, now),
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    return {
        "user_id": str(user_row["id"]),
        "name": str(user_row["name"]),
        "email": str(user_row["email"]),
        "raw_token": raw_token,
        "expires_at": expires_at,
    }


def verify_password_reset_token(
    raw_token: str,
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """
    Verify a raw password-reset token against stored SHA-256 hashes.
    Raises InvalidResetTokenError if malformed, unknown, expired, or already used.
    """
    if not isinstance(raw_token, str):
        raise InvalidResetTokenError("This password reset link is invalid or has expired.")
    clean_token = raw_token.strip()
    if len(clean_token) < 20 or len(clean_token) > 256:
        raise InvalidResetTokenError("This password reset link is invalid or has expired.")

    init_auth_tables(db_path)
    candidate_hash = _hash_reset_token(clean_token)
    now = time.time()

    with get_db_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, user_id, token_hash, expires_at, used
            FROM password_reset_tokens
            WHERE token_hash = ?;
            """,
            (candidate_hash,),
        ).fetchone()

    if row is None or not hmac.compare_digest(str(row["token_hash"]), candidate_hash):
        raise InvalidResetTokenError("This password reset link is invalid or has expired.")
    if int(row["used"]) != 0 or float(row["expires_at"]) <= now:
        raise InvalidResetTokenError("This password reset link is invalid or has expired.")

    return {
        "valid": True,
        "expires_at": float(row["expires_at"]),
    }


def reset_password_with_token(
    raw_token: str,
    new_password: str,
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """
    Validate a reset token, hash `new_password` with Argon2id, update the user's
    password_hash atomically, consume the token single-use, and revoke all existing
    sessions for that user.
    """
    if not isinstance(raw_token, str):
        raise InvalidResetTokenError("This password reset link is invalid or has expired.")
    clean_token = raw_token.strip()
    if len(clean_token) < 20 or len(clean_token) > 256:
        raise InvalidResetTokenError("This password reset link is invalid or has expired.")

    new_pw_hash = hash_password(new_password)
    init_auth_tables(db_path)
    candidate_hash = _hash_reset_token(clean_token)
    now = time.time()
    invalid_token = False

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            row = conn.execute(
                """
                SELECT id, user_id, token_hash, expires_at, used
                FROM password_reset_tokens
                WHERE token_hash = ?;
                """,
                (candidate_hash,),
            ).fetchone()

            if (
                row is None
                or not hmac.compare_digest(str(row["token_hash"]), candidate_hash)
                or int(row["used"]) != 0
                or float(row["expires_at"]) <= now
            ):
                invalid_token = True
                conn.execute("ROLLBACK;")
            else:
                consume_cursor = conn.execute(
                    """
                    UPDATE password_reset_tokens
                    SET used = 1, used_at = ?
                    WHERE id = ? AND used = 0;
                    """,
                    (now, row["id"]),
                )
                if int(consume_cursor.rowcount or 0) != 1:
                    invalid_token = True
                    conn.execute("ROLLBACK;")
                else:
                    user_id = row["user_id"]
                    # Invalidate all remaining unused reset tokens for this user
                    conn.execute(
                        """
                        UPDATE password_reset_tokens
                        SET used = 1, used_at = ?
                        WHERE user_id = ? AND used = 0;
                        """,
                        (now, user_id),
                    )
                    # Update Argon2id password hash
                    conn.execute(
                        "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?;",
                        (new_pw_hash, now, user_id),
                    )
                    # Revoke all active sessions for security
                    conn.execute(
                        "UPDATE sessions SET revoked = 1 WHERE user_id = ?;",
                        (user_id,),
                    )
                    conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    if invalid_token:
        raise InvalidResetTokenError("This password reset link is invalid or has expired.")

    return {
        "success": True,
        "message": "Your password has been reset. Please sign in with your new password.",
    }


def update_user_profile(
    user_id: str,
    name: str,
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Update the authenticated user's display name in SQLite."""
    clean_name = normalize_name(name)
    init_auth_tables(db_path)
    now = time.time()

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            cursor = conn.execute(
                "UPDATE users SET name = ?, updated_at = ? WHERE id = ?;",
                (clean_name, now, user_id),
            )
            if int(cursor.rowcount or 0) != 1:
                conn.execute("ROLLBACK;")
                raise InvalidCredentialsError("User account not found.")
            row = conn.execute(
                "SELECT id, name, email, created_at FROM users WHERE id = ?;",
                (user_id,),
            ).fetchone()
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    return _public_user_dict(row)


def change_user_password(
    user_id: str,
    current_password: str,
    new_password: str,
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """
    Verify the user's current password via Argon2id, update to the new Argon2id hash,
    revoke all prior sessions, and issue a fresh active session for the caller.
    """
    if not isinstance(current_password, str) or not current_password:
        raise InvalidCredentialsError("Current password is incorrect.")

    init_auth_tables(db_path)
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            "SELECT id, name, email, password_hash, created_at FROM users WHERE id = ?;",
            (user_id,),
        ).fetchone()

    if row is None or not verify_password(current_password, row["password_hash"]):
        raise InvalidCredentialsError("Current password is incorrect.")

    new_pw_hash = hash_password(new_password)
    now = time.time()

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?;",
                (new_pw_hash, now, user_id),
            )
            conn.execute(
                "UPDATE sessions SET revoked = 1 WHERE user_id = ?;",
                (user_id,),
            )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise

    session_info = _create_session_for_user(user_id, db_path=db_path)
    return {
        "user": _public_user_dict(row),
        "access_token": session_info["access_token"],
        "token_type": "bearer",
        "expires_at": session_info["expires_at"],
    }


def get_active_session_count(
    user_id: str,
    db_path: Optional[Union[str, Path]] = None,
) -> int:
    """Return the count of non-revoked, non-expired sessions for `user_id`."""
    init_auth_tables(db_path)
    now = time.time()
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM sessions
            WHERE user_id = ? AND revoked = 0 AND expires_at > ?;
            """,
            (user_id, now),
        ).fetchone()
    return int(row["cnt"]) if row is not None else 0


def revoke_other_sessions(
    user_id: str,
    current_raw_token: Optional[str],
    db_path: Optional[Union[str, Path]] = None,
) -> int:
    """Revoke all active sessions for `user_id` except the caller's current token."""
    init_auth_tables(db_path)
    keep_hash = _hash_session_token(current_raw_token.strip()) if current_raw_token else ""

    with get_db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            if keep_hash:
                cursor = conn.execute(
                    """
                    UPDATE sessions
                    SET revoked = 1
                    WHERE user_id = ? AND revoked = 0 AND token_hash != ?;
                    """,
                    (user_id, keep_hash),
                )
            else:
                cursor = conn.execute(
                    "UPDATE sessions SET revoked = 1 WHERE user_id = ? AND revoked = 0;",
                    (user_id,),
                )
            revoked_count = int(cursor.rowcount or 0)
            conn.execute("COMMIT;")
            return revoked_count
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise


STREAM_TOKEN_TTL_SECONDS = 4 * 60 * 60  # 4 hours
_STREAM_SIGNING_SECRET_CACHE: Optional[str] = None


def _get_stream_signing_secret(db_path: Optional[Union[str, Path]] = None) -> str:
    """
    Return a persistent server signing secret for scoped media stream tokens.
    Stored in SQLite `app_settings` so playback links survive idle periods.
    """
    global _STREAM_SIGNING_SECRET_CACHE
    if db_path is None and _STREAM_SIGNING_SECRET_CACHE:
        return _STREAM_SIGNING_SECRET_CACHE

    init_auth_tables(db_path)
    key_name = "stream_signing_secret"
    with get_db_connection(db_path) as conn:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?;",
            (key_name,),
        ).fetchone()
        if row is not None and row["value"]:
            secret = str(row["value"])
        else:
            secret = secrets.token_urlsafe(32)
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?);",
                    (key_name, secret),
                )
                saved_row = conn.execute(
                    "SELECT value FROM app_settings WHERE key = ?;",
                    (key_name,),
                ).fetchone()
                secret = str(saved_row["value"]) if saved_row is not None else secret
                conn.execute("COMMIT;")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
                raise

    if db_path is None:
        _STREAM_SIGNING_SECRET_CACHE = secret
    return secret


def create_stream_token(
    user_id: str,
    recording_id: str,
    ttl_seconds: int = STREAM_TOKEN_TTL_SECONDS,
    db_path: Optional[Union[str, Path]] = None,
) -> str:
    """
    Create a short-lived HMAC-signed token scoped strictly to streaming one recording.
    Allows cross-origin <video>/<audio> elements to stream when 3rd-party cookies are blocked.
    """
    exp = int(time.time()) + max(60, int(ttl_seconds))
    secret = _get_stream_signing_secret(db_path=db_path)
    payload = f"{user_id}:{recording_id}:{exp}".encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def verify_stream_token(
    token: str,
    user_id: str,
    recording_id: str,
    db_path: Optional[Union[str, Path]] = None,
) -> bool:
    """Verify a recording-scoped stream token matches user_id, recording_id, and expiry."""
    if not token or "." not in token or not user_id or not recording_id:
        return False
    exp_str, provided_sig = token.split(".", 1)
    try:
        exp = int(exp_str)
    except ValueError:
        return False
    if exp < int(time.time()):
        return False

    secret = _get_stream_signing_secret(db_path=db_path)
    payload = f"{user_id}:{recording_id}:{exp}".encode("utf-8")
    expected_sig = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected_sig, provided_sig)
