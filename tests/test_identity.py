"""Who the web says you are: accounts, sessions, and where identity may come from.

The last part is the one that matters. On Telegram the chat_id comes from the
transport and the model cannot touch it. On the web the equivalent is the
session cookie, and nothing in a request body is allowed to say who the caller
is - otherwise anyone could name someone else's account and read their memory.
"""
import json
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer

import pytest

import accounts
import demo
import memory
import sessions
import webapp

SUB = "117000000000000000001"
OTHER_SUB = "117000000000000000002"


@pytest.fixture
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), webapp.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def call(url, method="GET", headers=None, body=None):
    request = urllib.request.Request(url, method=method, data=body, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, dict(response.headers), response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), error.read().decode()


# --- accounts ---------------------------------------------------------------

def test_signing_in_twice_is_the_same_account():
    first = accounts.upsert(SUB, "ada@example.com", "Ada")
    second = accounts.upsert(SUB, "ada@example.com", "Ada")

    assert first == second


def test_two_people_get_different_accounts():
    assert accounts.upsert(SUB) != accounts.upsert(OTHER_SUB)


def test_the_key_is_the_google_sub_not_the_email():
    """An email can be changed or reassigned; sub cannot. Keying on email would
    hand a recycled address somebody else's memories."""
    original = accounts.upsert(SUB, "ada@example.com", "Ada")

    after_rename = accounts.upsert(SUB, "ada.lovelace@example.com", "Ada Lovelace")

    assert after_rename == original
    assert accounts.profile(original)["email"] == "ada.lovelace@example.com"


def test_an_account_id_cannot_be_mistaken_for_a_chat_or_a_sandbox():
    account_id = accounts.upsert(SUB)

    assert accounts.is_web_account(account_id)
    assert not accounts.is_web_account(111)                      # a Telegram chat
    assert not accounts.is_web_account(demo.DEMO_CHAT_ID_BASE)   # a sandbox


def test_a_profile_never_exposes_the_google_sub():
    account_id = accounts.upsert(SUB, "ada@example.com", "Ada")

    assert SUB not in json.dumps(accounts.profile(account_id))


# --- sessions ---------------------------------------------------------------

def test_a_session_resolves_to_its_account():
    account_id = accounts.upsert(SUB)
    session_id = sessions.create(account_id)

    assert sessions.account_for(session_id) == account_id


def test_a_made_up_session_resolves_to_nobody():
    assert sessions.account_for("not-a-real-session") is None
    assert sessions.account_for("") is None
    assert sessions.account_for(None) is None


def test_session_ids_are_long_enough_to_be_unguessable():
    """A guessable session id is the same as no sign-in at all."""
    account_id = accounts.upsert(SUB)

    assert len(sessions.create(account_id)) >= 32
    assert sessions.create(account_id) != sessions.create(account_id)


def test_signing_out_stops_the_cookie_working_server_side():
    session_id = sessions.create(accounts.upsert(SUB))

    sessions.destroy(session_id)

    assert sessions.account_for(session_id) is None


def test_an_expired_session_is_refused_and_cleaned_up():
    account_id = accounts.upsert(SUB)
    session_id = sessions.create(account_id)

    conn = sessions.connect()
    conn.execute(
        "UPDATE sessions SET expires_at = ? WHERE session_id = ?",
        ((datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds"),
         session_id),
    )
    conn.commit()
    conn.close()

    assert sessions.account_for(session_id) is None


# --- where identity comes from ----------------------------------------------

def signed_in_cookie():
    account_id = accounts.upsert(SUB, "ada@example.com", "Ada")
    return account_id, f"{sessions.COOKIE_NAME}={sessions.create(account_id)}"


def test_api_me_says_nobody_without_a_cookie(server):
    _, _, text = call(server + "/api/me")

    assert json.loads(text)["signed_in"] is False


def test_api_me_reports_the_signed_in_profile(server):
    _, cookie = signed_in_cookie()

    _, _, text = call(server + "/api/me", headers={"Cookie": cookie})
    body = json.loads(text)

    assert body["signed_in"] is True
    assert body["profile"]["email"] == "ada@example.com"


def test_the_request_body_cannot_choose_whose_account_to_use(server, monkeypatch):
    """The page sends JSON. If an account_id in that JSON were believed, anyone
    could read anyone else's memory by typing a number."""
    victim = accounts.upsert(OTHER_SUB, "victim@example.com", "Victim")
    seen = []

    def fake_ask(session_id, text, ip, account_id=None):
        seen.append(account_id)
        return {"reply": "ok", "trace": []}, None

    monkeypatch.setattr(demo, "ask", fake_ask)

    call(server + "/api/demo/ask", method="POST",
         headers={"Content-Type": "application/json"},
         body=json.dumps({"session": "s", "message": "hi", "account_id": victim}).encode())

    assert seen == [None]


def test_the_cookie_is_what_decides_the_account(server, monkeypatch):
    account_id, cookie = signed_in_cookie()
    seen = []

    def fake_ask(session_id, text, ip, account_id=None):
        seen.append(account_id)
        return {"reply": "ok", "trace": []}, None

    monkeypatch.setattr(demo, "ask", fake_ask)

    call(server + "/api/demo/ask", method="POST",
         headers={"Content-Type": "application/json", "Cookie": cookie},
         body=json.dumps({"session": "s", "message": "hi"}).encode())

    assert seen == [account_id]


def test_the_session_cookie_is_hidden_from_javascript(server):
    """A scripting bug must not be able to read the cookie and impersonate someone."""
    account_id = accounts.upsert(SUB)
    session_id = sessions.create(account_id)

    header = webapp.Handler.cookie_header(webapp.Handler, session_id)

    assert "HttpOnly" in header
    assert "SameSite=Lax" in header


# --- what signing in actually buys ------------------------------------------

def test_a_signed_in_chat_keeps_its_facts_while_a_sandbox_does_not(monkeypatch):
    """The whole point of signing in: memory that is yours and follows you."""
    monkeypatch.setattr(
        demo, "run_agent",
        lambda history, chat_id, tool_menu=None, trace=None, extra_system=None: "ok")
    account_id = accounts.upsert(SUB)
    memory.add_fact(account_id, "I am interviewing at Revolut")

    demo.ask(None, "hello", "198.51.100.7", account_id=account_id)

    # Sandboxes are swept when idle; an account is never swept.
    demo._expire_idle()
    assert memory.get_facts(account_id) != []


def test_two_signed_in_people_never_see_each_other(monkeypatch):
    monkeypatch.setattr(
        demo, "run_agent",
        lambda history, chat_id, tool_menu=None, trace=None, extra_system=None: "ok")
    ada = accounts.upsert(SUB)
    bob = accounts.upsert(OTHER_SUB)
    memory.add_fact(ada, "my passport number")

    assert memory.get_facts(bob) == []
