"""Loads the secret keys from .env so every other file can import them.

Other files use it like this:
    from config import GROQ_API_KEY
"""
import os
from pathlib import Path

from dotenv import load_dotenv

# The .env file sits in the same folder as this config.py file.
ENV_FILE = Path(__file__).parent / ".env"

# Read every NAME=value line from .env into the environment (os.environ).
load_dotenv(ENV_FILE)


def require(name):
    """Return the value of one key, or stop with a clear message if it is missing."""
    value = os.environ.get(name)

    if not value:
        raise RuntimeError(
            f"{name} is missing. Add a line {name}=... to {ENV_FILE} "
            f"(see .env.example for the names)."
        )

    # Catch the common mistake of copying .env.example without editing it.
    if value.startswith("your-"):
        raise RuntimeError(
            f"{name} still has the placeholder value from .env.example. "
            f"Replace it with your real key in {ENV_FILE}."
        )

    return value


def optional(name, default):
    """Return a setting, or the default if it is missing or still a placeholder.

    Used for features that are nice to have rather than required, so the bot
    still runs on a .env written before the feature existed.
    """
    value = os.environ.get(name)
    if not value or value.startswith("your-"):
        return default
    return value


# The one setting nothing works without: every front end ends up at the model.
GROQ_API_KEY = require("GROQ_API_KEY")

# Only bot.py needs this, so only bot.py insists on it. The terminal chat, the
# MCP server and the HTTP API all run without a Telegram bot existing at all,
# and making everyone register one just to try the agent is a pointless gate.
TELEGRAM_BOT_TOKEN = optional("TELEGRAM_BOT_TOKEN", None)

# --- Who "me" is, to things running on this machine -------------------------
# The terminal chat (python agent.py), the MCP server, and the dev entry points
# in gcal.py and gmail.py all need some chat id to act as. Telegram and the web
# never use these: their identity comes from the request, which is the whole
# point of the design.
#
# MY_CHAT_ID is optional. Set it to your own Telegram chat id and the terminal
# shares your phone's remembered facts and linked Google account. Leave it out
# and local tools get an identity of their own, so NOVA runs for someone who has
# not set up Telegram yet - a chat id is an obscure thing to demand up front.
# Kept clear of the ranges demo.py (-7,000,000 down) and accounts.py
# (-1,000,000,000 down) mint ids in, so the three can never be confused.
LOCAL_CHAT_ID_DEFAULT = -5_000_000


def resolve_chat_ids(raw):
    """Turn the raw MY_CHAT_ID setting into (my_chat_id, local_chat_id).

    Separated from the module body so it can be tested without rebuilding the
    environment: everything interesting about this setting is in these six lines.
    """
    if not raw:
        return None, LOCAL_CHAT_ID_DEFAULT

    # Everything in .env is text, but chat ids are numbers - convert it.
    try:
        chat_id = int(raw)
    except ValueError:
        raise RuntimeError(
            f"MY_CHAT_ID in {ENV_FILE} must be a whole number, e.g. MY_CHAT_ID=5551234, "
            f"or left out entirely."
        )
    return chat_id, chat_id


MY_CHAT_ID, LOCAL_CHAT_ID = resolve_chat_ids(optional("MY_CHAT_ID", ""))

# Path to the Google OAuth client file, relative to the project folder.
GOOGLE_CREDENTIALS_FILE = Path(__file__).parent / require("GOOGLE_CREDENTIALS_FILE")

# --- Letting other people link their own Google account (optional) ----------
# A second OAuth client, of type "Web application", because a Desktop client
# cannot redirect to a public address. If this file is absent the feature is
# simply off and /connect falls back to manual linking by the owner.
GOOGLE_WEB_CREDENTIALS_FILE = Path(__file__).parent / optional(
    "GOOGLE_WEB_CREDENTIALS_FILE", "credentials_web.json"
)

# The address Google sends people back to. http://localhost works for testing
# on your own machine; a public deployment needs an https address.
PUBLIC_BASE_URL = optional("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")

# The port the web server listens on. Behind a reverse proxy this stays
# a plain local port while the proxy handles https on 443.
OAUTH_PORT = int(optional("OAUTH_PORT", "8000"))

# Which address to listen on. 127.0.0.1 means "this machine only", which is
# right when a reverse proxy sits in front. Set 0.0.0.0 to serve the public
# directly, which is quicker to deploy but has no https of its own.
WEB_HOST = optional("WEB_HOST", "127.0.0.1")

# Whether to believe the X-Forwarded-For header. A proxy sets it to the real
# visitor's address; on an open socket anyone can send whatever they like, and
# the demo's per-visitor limit would count each forged address separately.
# So it is trusted only when we are told a proxy is in front.
TRUST_PROXY = optional("TRUST_PROXY", "false").lower() in ("1", "true", "yes")
