"""
Authentication and session management backed by EchoTrace's SQLite database.

Uses Argon2id (`argon2-cffi`) for salted password hashing and SHA-256 hashed
opaque session tokens stored in SQLite for revocable server-side sessions.
"""

import hashlib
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
