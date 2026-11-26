"""Browser sessions: the cookie that says who is signed in.

The cookie holds nothing but a long random id. Everything else lives in this
table, which means the cookie reveals no information, cannot be tampered with
into saying something else, and can be revoked instantly by deleting its row.
The alternative - a signed cookie carrying the account id - needs a signing
secret and cannot be revoked before it expires.

Sessions live in the database rather than in memory so that restarting the
server does not sign everybody out.
"""
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Same database file as memory.py, tokens.py and accounts.py.
DB_FILE = Path(__file__).parent / "memory.db"

COOKIE_NAME = "nova_session"

# How long a sign-in lasts without being used.
SESSION_DAYS = 30


def connect():
    """Open the database, creating the sessions table the first time."""
    conn = sqlite3.connect(DB_FILE)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            session_id TEXT    PRIMARY KEY,
            account_id INTEGER NOT NULL,
            created_at TEXT    NOT NULL,
            expires_at TEXT    NOT NULL
        )
    """)
    return conn


def _now():
    return datetime.now(timezone.utc)


def create(account_id):
    """Start a session for this account. Returns the id to put in the cookie."""
    # 32 bytes from the operating system's secure random source: a session id
    # that can be guessed is the same as no sign-in at all.
    session_id = secrets.token_urlsafe(32)
    now = _now()

    conn = connect()
    conn.execute(
        "INSERT INTO sessions (session_id, account_id, created_at, expires_at) "
        "VALUES (?, ?, ?, ?)",
        (session_id, account_id,
         now.isoformat(timespec="seconds"),
         (now + timedelta(days=SESSION_DAYS)).isoformat(timespec="seconds")),
    )
    conn.commit()
    conn.close()
    return session_id


def account_for(session_id):
    """The account this session belongs to, or None if it is unknown or expired."""
    if not session_id:
        return None

    conn = connect()
    row = conn.execute(
        "SELECT account_id, expires_at FROM sessions WHERE session_id = ?",
        (session_id,),
    ).fetchone()
    conn.close()

    if row is None:
        return None

    if datetime.fromisoformat(row[1]) <= _now():
        destroy(session_id)
        return None

    return row[0]


def destroy(session_id):
    """End one session. Signing out must take effect on the server, not just in the browser."""
    if not session_id:
        return
    conn = connect()
    conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
    conn.commit()
    conn.close()


def drop_expired():
    """Clear out sessions nobody came back for. Returns how many were removed."""
    conn = connect()
    cursor = conn.execute(
        "DELETE FROM sessions WHERE expires_at <= ?", (_now().isoformat(timespec="seconds"),)
    )
    conn.commit()
    conn.close()
    return cursor.rowcount
