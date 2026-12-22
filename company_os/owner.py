"""Owner sign-in. Only a signed-in owner session can decide, resume or set a budget."""
import hashlib
import hmac
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import timedelta

from . import activity, clock
from .db import transaction

SESSION_LENGTH = timedelta(hours=12)
LOCK_AFTER = 5
LOCK_LENGTH = timedelta(minutes=15)
# Short is acceptable only because the dashboard answers on this computer alone and
# locks after five wrong tries. Raise it before the dashboard is put online.
MIN_PASSWORD = 6
_SCRYPT = {"n": 2**15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024}


class SignInRefused(Exception):
    pass


@dataclass(frozen=True)
class OwnerSession:
    id: int
    csrf: str


def _hash_password(password: str, salt: bytes) -> str:
    return salt.hex() + ":" + hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT).hex()


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def set_password(conn: sqlite3.Connection, password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"use at least {MIN_PASSWORD} characters")
    with transaction(conn):
        conn.execute(
            "INSERT INTO owner_account VALUES (1, ?) "
            "ON CONFLICT (id) DO UPDATE SET password_hash = excluded.password_hash",
            (_hash_password(password, secrets.token_bytes(16)),),
        )
        # A new password signs out every browser.
        conn.execute(
            "UPDATE owner_sessions SET ended_at = ? WHERE ended_at IS NULL", (clock.stamp(clock.now()),)
        )
        activity.record(conn, "owner", "owner.password_set", "owner", "Owner password set")


def sign_in(conn: sqlite3.Connection, password: str) -> str:
    """Check the password and return a new session token."""
    moment = clock.now()
    since = clock.stamp(moment - LOCK_LENGTH)
    failures = conn.execute("SELECT COUNT(*) FROM login_failures WHERE at > ?", (since,)).fetchone()[0]
    if failures >= LOCK_AFTER:
        raise SignInRefused("Too many wrong passwords. Try again in 15 minutes.")
    account = conn.execute("SELECT password_hash FROM owner_account").fetchone()
    if account is None:
        raise SignInRefused("No owner password is set yet. Run: company-os set-password")
    salt = bytes.fromhex(account["password_hash"].split(":")[0])
    if not hmac.compare_digest(_hash_password(password, salt), account["password_hash"]):
        with transaction(conn):
            conn.execute("INSERT INTO login_failures VALUES (?)", (clock.stamp(moment),))
            activity.record(conn, "system", "owner.sign_in_failed", "owner", "Wrong owner password entered")
        raise SignInRefused("That password is not right.")
    token = secrets.token_urlsafe(32)
    with transaction(conn):
        conn.execute("DELETE FROM login_failures")
        conn.execute(
            "INSERT INTO owner_sessions (token_hash, csrf, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (_hash_token(token), secrets.token_urlsafe(24), clock.stamp(moment),
             clock.stamp(moment + SESSION_LENGTH)),
        )
        activity.record(conn, "owner", "owner.signed_in", "owner", "Owner signed in")
    return token


def session(conn: sqlite3.Connection, token: str | None) -> OwnerSession | None:
    if not token:
        return None
    row = conn.execute(
        "SELECT id, csrf FROM owner_sessions WHERE token_hash = ? AND ended_at IS NULL AND expires_at > ?",
        (_hash_token(token), clock.stamp(clock.now())),
    ).fetchone()
    return OwnerSession(row["id"], row["csrf"]) if row else None


def sign_out(conn: sqlite3.Connection, who: OwnerSession) -> None:
    conn.execute("UPDATE owner_sessions SET ended_at = ? WHERE id = ?", (clock.stamp(clock.now()), who.id))
