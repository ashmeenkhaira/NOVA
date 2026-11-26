"""Pending requests waiting on a trip to Google and back.

Two things send a user to Google: /connect in Telegram, which links a Google
account to a chat, and the Sign in button on the web page. Both come back to
the same callback, so each request carries a random "state" value recording
which it was, and for /connect, which chat asked.

Why the random value matters: without it, anyone who could reach the callback
could link a Google account to a chat id of their choosing. The state is
unguessable, single-use, and short-lived, so a callback can only ever complete
a link that this bot actually started.

In memory only - a restart just means sending /connect again.
"""
import secrets
import time

# How long a sign-in link stays usable.
LINK_TIMEOUT_SECONDS = 10 * 60

# What a request was for. The callback behaves completely differently for each,
# so it must never have to guess.
LINK = "link"        # /connect: attach a Google account to a Telegram chat
SIGN_IN = "sign-in"  # the web page: prove who someone is, and start a session

# {state: {"chat_id": ..., "purpose": ..., "expires_at": ...}}
pending = {}


def create(chat_id, purpose=LINK):
    """Start a request. Returns the state value for the URL.

    chat_id is None for a web sign-in, where nobody is identified yet - that is
    the whole point of the trip.
    """
    _drop_expired()
    # token_urlsafe uses the operating system's secure random source, so the
    # value cannot be guessed or predicted from earlier ones.
    state = secrets.token_urlsafe(32)
    pending[state] = {
        "chat_id": chat_id,
        "purpose": purpose,
        "expires_at": time.time() + LINK_TIMEOUT_SECONDS,
    }
    return state


def claim(state):
    """Return the request this state belongs to, or None if unknown or expired.

    The state is removed on use, so the same callback URL can never be replayed.
    """
    _drop_expired()
    return pending.pop(state, None)


def cancel(chat_id):
    """Drop any link requests this chat has open (e.g. after /disconnect)."""
    for state in [s for s, r in pending.items() if r["chat_id"] == chat_id]:
        del pending[state]


def _drop_expired():
    """Forget link requests nobody completed in time."""
    now = time.time()
    for state in [s for s, r in pending.items() if r["expires_at"] <= now]:
        del pending[state]
