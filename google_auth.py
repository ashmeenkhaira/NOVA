"""Google sign-in, one account per chat.

Tokens live in the database (tokens.py), keyed by chat_id, so each person can
connect their own Google account. gcal.py and gmail.py ask here for the
credentials belonging to whoever is asking.

Sign in on this machine (opens a browser):
    python google_auth.py              # connects the owner's chat
    python google_auth.py 5551234      # connects someone else's chat id
"""
import json
import os
import sys
from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2 import id_token
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow, InstalledAppFlow

import config
import tokens

# Every permission the bot needs, in one place:
#   calendar.events - see, create, edit and delete events (writes go through approvals.py)
#   gmail.readonly  - read emails and labels; cannot send, delete or change anything
#   gmail.compose   - create drafts. Google's scope also allows sending, but this
#                     code never sends: there is no send function or send tool.
SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
]

# Signing in asks for none of that. These three only say who someone is, and
# Google classes them as non-sensitive: no verification, no cap on how many
# people can use them, no "unverified app" warning.
#
# The scopes above are a different matter. calendar.events is sensitive and
# gmail.readonly is restricted - the latter needs a yearly paid security
# assessment before anyone outside the test-user list may grant it. Keeping
# the two apart is why anyone can sign in today while connecting data is a
# separate, later question. Authentication is not authorization.
IDENTITY_SCOPES = ["openid", "email", "profile"]

# The old single-user token file. Still read once, to carry an existing
# sign-in into the database; new tokens are never written here.
LEGACY_TOKEN_FILE = Path(__file__).parent / "token.json"


# Where Google sends people back to after they approve. Must match a redirect
# URI registered on the Web application client in Google Cloud Console.
CALLBACK_PATH = "/connected"

# Google often hands back a slightly different scope list than was asked for -
# a different order, or extras like "openid" it adds on its own. The oauthlib
# library treats any difference as an error and refuses the token.
#
# Relaxing that check is safe here because we do the check properly ourselves:
# get_credentials() below compares the scopes Google actually GRANTED against
# the ones we need, and throws the token away if any are missing.
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")


class NotConnected(Exception):
    """This chat has no usable Google account - it needs to connect one."""


# --- Linking from the user's own device -------------------------------------
# Needs a second OAuth client of type "Web application". A Desktop client can
# only redirect to localhost, which is useless for someone on their own phone.

def web_linking_available():
    """True if the Web application client file is present, so /connect can send a link."""
    return config.GOOGLE_WEB_CREDENTIALS_FILE.exists()


def _web_client_id():
    """The Web application client's id, needed to check an ID token is meant for us."""
    data = json.loads(config.GOOGLE_WEB_CREDENTIALS_FILE.read_text())
    return (data.get("web") or data.get("installed"))["client_id"]


def _web_flow(state=None, scopes=None):
    """The OAuth conversation with Google, for the hosted sign-in flow."""
    return Flow.from_client_secrets_file(
        str(config.GOOGLE_WEB_CREDENTIALS_FILE),
        scopes=scopes or SCOPES,
        redirect_uri=config.PUBLIC_BASE_URL + CALLBACK_PATH,
        state=state,
    )


# --- Signing in (identity only) ---------------------------------------------

def build_signin_url(state):
    """The Google URL for someone signing in to the web page.

    No offline access and no forced consent: we are not storing a token for
    later, only reading who this is, once. Asking for a refresh token we would
    never use would be asking for more than the job needs.
    """
    url, _ = _web_flow(state, scopes=IDENTITY_SCOPES).authorization_url(
        # The library defaults to offline, which asks Google for a refresh token.
        # Signing in reads who someone is once and never acts for them later, so
        # a refresh token would be a credential we hold and have no use for.
        access_type="online",
        prompt="select_account",
    )
    return url


def exchange_signin_code(state, code):
    """Swap the one-time code for a verified identity.

    Returns {"sub", "email", "name", "picture"}.

    The ID token is a JWT from Google, and verify_oauth2_token checks its
    signature against Google's published keys, its expiry, its issuer, and that
    its audience is this client. Reading the claims without that check would
    accept a token minted by anyone, or one issued for a different app.
    """
    flow = _web_flow(state, scopes=IDENTITY_SCOPES)
    flow.fetch_token(code=code)

    claims = id_token.verify_oauth2_token(
        flow.credentials.id_token, Request(), _web_client_id()
    )
    return {
        "sub": claims["sub"],
        "email": claims.get("email"),
        "name": claims.get("name"),
        "picture": claims.get("picture"),
    }


# --- Connecting data (calendar and Gmail) -----------------------------------

def build_auth_url(state):
    """The Google sign-in URL to send to a user who wants to link their account."""
    url, _ = _web_flow(state).authorization_url(
        # Without this Google grants an hour of access and no way to renew it.
        access_type="offline",
        # Force the consent screen, so a returning user still gets a refresh
        # token instead of Google silently skipping it.
        prompt="consent",
    )
    return url


def exchange_code(state, code):
    """Swap the one-time code Google sent back for real credentials.

    The code is useless on its own: exchanging it also requires the client
    secret, which only this server holds.
    """
    flow = _web_flow(state)
    flow.fetch_token(code=code)
    return flow.credentials


def _import_legacy_token(chat_id):
    """One-time: carry the old token.json into the database for the owner."""
    if config.MY_CHAT_ID is None or chat_id != config.MY_CHAT_ID:
        return
    if not LEGACY_TOKEN_FILE.exists():
        return
    if tokens.has_token(chat_id):
        return
    tokens.save_token(chat_id, LEGACY_TOKEN_FILE.read_text())
    print(f"[info] imported token.json into the database for chat {chat_id}")


def get_credentials(chat_id):
    """Valid Google credentials for this chat.

    Raises NotConnected if this chat has no account linked, if the saved token
    does not cover the permissions we need, or if Google refuses to renew it
    (e.g. the 7-day limit for apps in Testing mode). Callers do not need to
    handle that themselves - run_tool turns it into a friendly message.
    """
    _import_legacy_token(chat_id)

    raw = tokens.get_token(chat_id)
    if raw is None:
        raise NotConnected(f"chat {chat_id} has no Google account linked")

    # Load WITHOUT passing SCOPES. Passing them overwrites the credential's
    # scope list with what we are asking for, which would make the check below
    # always pass - it has to read the scopes Google actually granted.
    creds = Credentials.from_authorized_user_info(json.loads(raw))

    # A token approved for fewer permissions cannot do everything we need.
    if not creds.has_scopes(SCOPES):
        tokens.delete_token(chat_id)
        raise NotConnected("the linked account is missing some permissions")

    if creds.expired and creds.refresh_token:
        try:
            # The token lasts about an hour; refreshing gets a new one silently.
            creds.refresh(Request())
            tokens.save_token(chat_id, creds.to_json())
        except RefreshError:
            # Google refused - the sign-in has to be done again.
            tokens.delete_token(chat_id)
            raise NotConnected("the Google sign-in expired")

    if not creds.valid:
        raise NotConnected("the saved Google token is not usable")
    return creds


def sign_in(chat_id):
    """Sign in through a browser ON THIS MACHINE and save the token for chat_id.

    Only works where a browser is available, so today it is the owner linking
    an account from their own laptop. A hosted sign-in flow would let other
    people connect from their own device.
    """
    if os.environ.get("NOVA_HEADLESS"):
        raise RuntimeError(
            "No browser on this machine. Run 'python google_auth.py' on your laptop instead."
        )

    # Opens your browser at Google's sign-in page. After you approve, Google
    # sends the token back to a temporary local web server.
    flow = InstalledAppFlow.from_client_secrets_file(str(config.GOOGLE_CREDENTIALS_FILE), SCOPES)
    creds = flow.run_local_server(port=0)
    tokens.save_token(chat_id, creds.to_json())
    return creds


if __name__ == "__main__":
    # Optional argument: whose chat to link. Defaults to the owner.
    chat_id = int(sys.argv[1]) if len(sys.argv) > 1 else config.LOCAL_CHAT_ID

    creds = sign_in(chat_id)
    print(f"Signed in and saved for chat {chat_id}. Permissions granted:")
    for scope in creds.scopes:
        print("  ", scope)
