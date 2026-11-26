"""The public demo: a sandbox chat on the landing page, for people with no Telegram.

A visitor types into a box on the home page instead of into Telegram. Everything
behind that box is the real thing - the same run_agent, the same tool registry,
the same approval gate. Only three things are different:

  * each browser gets its own throwaway chat id, so visitors never see each
    other's remembered facts. That isolation is not special-cased here: it is
    the same per-chat rule the Telegram bot already relies on.
  * no Google account is linked to a demo chat, so the calendar and Gmail tools
    refuse. That refusal is the point - it is the access rule working in public.
  * there are hard caps, because this spends a real API quota for anyone who
    finds the page.

A demo session is deliberately forgettable: after DEMO_IDLE_MINUTES with no
message its history and its saved facts are deleted.
"""
import secrets
import threading
from datetime import datetime, timezone

import approvals
import memory
import tools
from agent import run_agent

# Telegram user ids are positive and group ids have thirteen digits, so this
# seven-digit negative range cannot collide with a real chat.
DEMO_CHAT_ID_BASE = -7_000_000

# get_weather is a fake that always returns the same made-up weather. It is
# fine in a learning exercise and dishonest in a public demo, so it is left out.
# Everything else is offered exactly as the bot offers it.
HIDDEN_TOOLS = {"get_weather"}

# Telegram renders markdown; the demo's chat bubbles are plain text, so a reply
# full of tables and asterisks reads as noise. Asked for on the demo only, which
# is why it is a per-call addition rather than a change to the shared prompt.
PLAIN_TEXT_ONLY = (
    "Reply in plain prose. Do not use markdown: no tables, no headings, no asterisks "
    "for bold or italics, and no backticks. Keep it to a few short sentences."
)

MAX_HISTORY = 20            # messages kept per demo chat, as in bot.py
DEMO_IDLE_MINUTES = 30      # a silent session is forgotten after this
MAX_SESSIONS = 500          # refuse new sessions beyond this, to bound memory
PER_IP_DAILY = 15           # messages one anonymous address may send in a day
PER_ACCOUNT_DAILY = 60      # more for someone who signed in: they are identifiable
GLOBAL_DAILY = 400          # messages the demo answers in a day, in total

STARTED_AT = datetime.now(timezone.utc)

# Guards every dictionary below. The HTTP server is threaded, so two visitors
# can be served at the same moment.
_lock = threading.Lock()

# {session_id: {"chat_id": ..., "last_seen": datetime}} - anonymous sandboxes only.
_sessions = {}
_next_chat_id = DEMO_CHAT_ID_BASE

# Recent messages, keyed by whichever integer identifies the chat: a sandbox id
# for anonymous visitors, an account id for someone signed in. Held in memory,
# like bot.py's, so a restart clears it. Saved facts are the part that lasts.
_histories = {}

# One day's counting, dropped at midnight UTC.
_usage = {"date": None, "total": 0, "by_ip": {}, "by_account": {}}

_messages_served = 0


def demo_tool_menu():
    """The tool menu the demo offers: everything the bot has, minus the fakes."""
    return [entry for entry in tools.tool_menu()
            if entry["function"]["name"] not in HIDDEN_TOOLS]


DEMO_TOOL_MENU = demo_tool_menu()


def plain_text(answer):
    """Strip the markdown the model produces anyway, so the bubble reads cleanly.

    PLAIN_TEXT_ONLY asks for this, and the model mostly complies - but a prompt is
    a request, not a guarantee, and it still returns bullet lists. Asking politely
    and then enforcing in code is the same pattern as the approval gate, in a much
    smaller place.
    """
    lines = []

    for line in answer.splitlines():
        stripped = line.lstrip()
        indent = line[:len(line) - len(stripped)]
        # A leading dash or star is a list item; a doubled star is bold, not a list.
        if stripped[:2] in ('- ', '* ') and not stripped.startswith('**'):
            stripped = '• ' + stripped[2:]
        lines.append(indent + stripped)

    text = "\n".join(lines)
    text = text.replace("**", "").replace("`", "")

    # Markdown leaves a blank line between blocks; one is enough in a chat bubble.
    while "\n\n\n" in text:
        text = text.replace("\n\n\n", "\n\n")
    return text.strip()


def _today():
    return datetime.now(timezone.utc).date().isoformat()


def _roll_day_if_needed():
    """Start the counting again at midnight UTC. Caller holds the lock."""
    today = _today()
    if _usage["date"] != today:
        _usage["date"] = today
        _usage["total"] = 0
        _usage["by_ip"] = {}
        _usage["by_account"] = {}


def _expire_idle():
    """Forget sessions that have gone quiet, and their saved facts. Caller holds the lock."""
    now = datetime.now(timezone.utc)
    for session_id, session in list(_sessions.items()):
        idle_minutes = (now - session["last_seen"]).total_seconds() / 60
        if idle_minutes > DEMO_IDLE_MINUTES:
            memory.forget_chat(session["chat_id"])
            _histories.pop(session["chat_id"], None)
            del _sessions[session_id]


def start_session():
    """Hand out a new sandbox chat. Returns (session_id, error) - one of them is None."""
    global _next_chat_id

    with _lock:
        _expire_idle()
        if len(_sessions) >= MAX_SESSIONS:
            return None, "The demo is busy right now. Please try again in a few minutes."

        _next_chat_id -= 1
        session_id = secrets.token_urlsafe(16)
        _sessions[session_id] = {
            "chat_id": _next_chat_id,
            "last_seen": datetime.now(timezone.utc),
        }
        return session_id, None


def _check_quota(ip):
    """Return an error message if this address has run out, else None. Caller holds the lock."""
    _roll_day_if_needed()

    if _usage["total"] >= GLOBAL_DAILY:
        return ("The demo has used up today's quota - it runs on a free API tier. "
                "The code and the full write-up are on GitHub.")

    if _usage["by_ip"].get(ip, 0) >= PER_IP_DAILY:
        return (f"That is {PER_IP_DAILY} messages, which is the limit for a visitor who has not "
                "signed in. Sign in with Google for more, and for memory that follows you.")

    return None


def _check_account_quota(account_id):
    """The same, for someone signed in. Caller holds the lock.

    Counted per account rather than per address, because the account is the
    thing we actually know: one person on three devices is one account, and
    changing address does not reset anything.
    """
    _roll_day_if_needed()

    if _usage["total"] >= GLOBAL_DAILY:
        return ("NOVA has used up today's quota - it runs on a free API tier. "
                "The code and the full write-up are on GitHub.")

    if _usage["by_account"].get(account_id, 0) >= PER_ACCOUNT_DAILY:
        return f"That is {PER_ACCOUNT_DAILY} messages today, which is the daily limit per account."

    return None


def ask(session_id, text, ip, account_id=None):
    """Answer one message. Returns (answer, error) - one of them is None.

    account_id identifies someone who has signed in with Google; their chat is
    their account, so their remembered facts follow them between devices and
    survive a restart. Without it this is an anonymous sandbox keyed by
    session_id, thrown away when it goes quiet.

    Both paths run the same loop, the same registry and the same approval gate.
    The only difference is which integer identifies the chat - which is exactly
    the property that let the web front end exist at all.

    answer is {"reply": text, "trace": [...]}, where trace is what the agent loop
    did to produce it: the round trips and every tool call with its arguments and
    result. The page shows it, because an agent that only prints text looks like
    any other chat box.
    """
    global _messages_served

    text = (text or "").strip()
    if not text:
        return None, "Say something first."
    if len(text) > 500:
        return None, "That is longer than the demo allows. Try a shorter message."

    with _lock:
        if account_id is not None:
            chat_id = account_id
            quota_error = _check_account_quota(account_id)
        else:
            session = _sessions.get(session_id)
            if session is None:
                return None, "This demo session has expired. Reload the page to start a new one."
            session["last_seen"] = datetime.now(timezone.utc)
            chat_id = session["chat_id"]
            quota_error = _check_quota(ip)

        if quota_error:
            return None, quota_error

        _usage["total"] += 1
        _usage["by_ip"][ip] = _usage["by_ip"].get(ip, 0) + 1
        if account_id is not None:
            _usage["by_account"][account_id] = _usage["by_account"].get(account_id, 0) + 1

        history = _histories.setdefault(chat_id, [])

    # Is a write action waiting for approval? Then this message answers it, and
    # code decides - the model never sees the question.
    outcome = approvals.handle_reply(chat_id, text)
    if outcome is not None:
        history.append({"role": "user", "content": text})
        history.append({"role": "assistant", "content": outcome})
        _trim(chat_id, history)
        # An approval is decided by code alone, so there is no loop to show.
        return {"reply": outcome, "trace": []}, None

    history.append({"role": "user", "content": text})
    trace = []

    try:
        # The model call happens outside the lock: it takes seconds, and holding
        # the lock across it would make visitors queue behind each other.
        answer = run_agent(history, chat_id, tool_menu=DEMO_TOOL_MENU, trace=trace,
                           extra_system=PLAIN_TEXT_ONLY)
    except Exception as error:
        history.pop()  # forget the unanswered question
        print(f"[error] demo: {error!r}")
        return None, "Something went wrong answering that. Please try again."

    if not answer:
        answer = "(I had nothing to say - try asking another way.)"
    answer = plain_text(answer)

    # The waiting action is described by our code, never by the model.
    answer += approvals.approval_prompt(chat_id)
    history.append({"role": "assistant", "content": answer})
    _trim(chat_id, history)

    with _lock:
        _messages_served += 1

    return {"reply": answer, "trace": trace}, None


def _trim(chat_id, history):
    """Keep only the newest messages, as bot.py does."""
    with _lock:
        _histories[chat_id] = history[-MAX_HISTORY:]


def stats():
    """Numbers for the live counters on the page."""
    with _lock:
        _roll_day_if_needed()
        uptime = datetime.now(timezone.utc) - STARTED_AT
        return {
            "uptime_hours": round(uptime.total_seconds() / 3600, 1),
            "messages_served": _messages_served,
            "active_sessions": len(_sessions),
            "today_remaining": max(0, GLOBAL_DAILY - _usage["total"]),
        }
