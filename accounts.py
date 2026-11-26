"""Web accounts: one row per Google account that has ever signed in.

Everything downstream of the agent - memories, tokens, approvals - is keyed by
one integer identifying whose data it is. On Telegram that integer is the
chat_id. On the web there is no chat, so this file mints a stable integer for
each Google account and that is used in its place.

The three identity spaces are kept apart on purpose, so an id can never be
mistaken for one from another front end:

    Telegram chats      positive, from Telegram
    demo sandboxes      -7,000,001 downwards   (demo.py)
    web accounts        -1,000,000,001 downwards  (here)

The key is Google's "sub" claim, not the email address. An email can be changed
or reassigned; sub is permanent for that account, which is why Google documents
it as the only safe identifier to store.
"""
import sqlite3
from datetime import datetime
from pathlib import Path

# Same database file as memory.py and tokens.py - one file, several tables.
DB_FILE = Path(__file__).parent / "memory.db"

# Web account ids start here and count downwards, well clear of the demo range.
ACCOUNT_ID_BASE = -1_000_000_000


def connect():
    """Open the database, creating the accounts table the first time."""
    conn = sqlite3.connect(DB_FILE)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS accounts (
            rowid_alias INTEGER PRIMARY KEY AUTOINCREMENT,
            google_sub  TEXT    NOT NULL UNIQUE,
            email       TEXT,
            name        TEXT,
            picture     TEXT,
            created_at  TEXT    NOT NULL,
            last_seen   TEXT    NOT NULL
        )
    """)
    return conn


def _account_id(row_id):
    """Turn a table row number into the id the rest of the app uses."""
    return ACCOUNT_ID_BASE - row_id


def upsert(google_sub, email=None, name=None, picture=None):
    """Find or create the account for this Google user. Returns its account_id.

    Called on every sign-in, so the profile details stay current and last_seen
    is updated. google_sub is UNIQUE, so signing in twice can never create a
    second account for the same person.
    """
    now = datetime.now().isoformat(timespec="seconds")
    conn = connect()

    existing = conn.execute(
        "SELECT rowid_alias FROM accounts WHERE google_sub = ?", (google_sub,)
    ).fetchone()

    if existing is None:
        cursor = conn.execute(
            "INSERT INTO accounts (google_sub, email, name, picture, created_at, last_seen) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (google_sub, email, name, picture, now, now),
        )
        row_id = cursor.lastrowid
    else:
        row_id = existing[0]
        conn.execute(
            "UPDATE accounts SET email = ?, name = ?, picture = ?, last_seen = ? "
            "WHERE rowid_alias = ?",
            (email, name, picture, now, row_id),
        )

    conn.commit()
    conn.close()
    return _account_id(row_id)


def profile(account_id):
    """The stored details for one account, or None. Never includes google_sub."""
    conn = connect()
    row = conn.execute(
        "SELECT email, name, picture FROM accounts WHERE rowid_alias = ?",
        (ACCOUNT_ID_BASE - account_id,),
    ).fetchone()
    conn.close()

    if row is None:
        return None
    return {"email": row[0], "name": row[1], "picture": row[2]}


def is_web_account(account_id):
    """True if this id was minted here, rather than coming from Telegram or the demo."""
    return isinstance(account_id, int) and account_id <= ACCOUNT_ID_BASE
