"""demo.py: the public sandbox chat, its isolation and its limits.

No test here reaches Groq: run_agent is replaced with a fake that records what
it was asked and returns a fixed answer.
"""
import pytest

import approvals
import demo
import memory

IP = "198.51.100.7"
OTHER_IP = "198.51.100.8"


@pytest.fixture(autouse=True)
def empty_demo():
    """Each test starts with no sessions and no messages counted today."""
    demo._sessions.clear()
    demo._usage.update({"date": None, "total": 0, "by_ip": {}})
    yield
    demo._sessions.clear()


@pytest.fixture
def fake_agent(monkeypatch):
    """Replace the model call. Returns the list of (history, chat_id) it saw."""
    calls = []

    def run_agent(history, chat_id, tool_menu=None, trace=None, extra_system=None):
        calls.append((list(history), chat_id))
        if trace is not None:
            trace.append({"kind": "round", "n": 1, "tokens": 42})
        return "fake answer"

    monkeypatch.setattr(demo, "run_agent", run_agent)
    return calls


# --- isolation --------------------------------------------------------------

def test_each_visitor_gets_their_own_chat_id(fake_agent):
    first, _ = demo.start_session()
    second, _ = demo.start_session()

    assert demo._sessions[first]["chat_id"] != demo._sessions[second]["chat_id"]


def test_demo_chat_ids_cannot_collide_with_a_telegram_chat():
    session_id, _ = demo.start_session()

    # Telegram user ids are positive; group ids have thirteen digits.
    chat_id = demo._sessions[session_id]["chat_id"]
    assert chat_id < 0
    assert chat_id > -1_000_000_000


def test_one_visitor_never_sees_another_visitors_facts(fake_agent):
    first, _ = demo.start_session()
    second, _ = demo.start_session()
    memory.add_fact(demo._sessions[first]["chat_id"], "my name is Ada")

    assert memory.get_facts(demo._sessions[second]["chat_id"]) == []


def test_an_expired_session_takes_its_facts_with_it(fake_agent):
    from datetime import datetime, timedelta, timezone

    session_id, _ = demo.start_session()
    chat_id = demo._sessions[session_id]["chat_id"]
    memory.add_fact(chat_id, "my name is Ada")

    demo._sessions[session_id]["last_seen"] = (
        datetime.now(timezone.utc) - timedelta(minutes=demo.DEMO_IDLE_MINUTES + 1)
    )
    demo.start_session()  # any new session sweeps the idle ones first

    assert session_id not in demo._sessions
    assert memory.get_facts(chat_id) == []


# --- the tool menu ----------------------------------------------------------

def test_the_fake_weather_tool_is_not_offered_in_public():
    names = [entry["function"]["name"] for entry in demo.demo_tool_menu()]

    assert "get_weather" not in names
    assert "search_web" in names


# --- limits -----------------------------------------------------------------

def test_a_visitor_runs_out_after_the_daily_allowance(fake_agent):
    session_id, _ = demo.start_session()

    for _ in range(demo.PER_IP_DAILY):
        answer, error = demo.ask(session_id, "hello", IP)
        assert error is None

    reply, error = demo.ask(session_id, "hello", IP)
    assert reply is None
    assert "limit" in error


def test_one_visitor_running_out_does_not_affect_another(fake_agent):
    session_id, _ = demo.start_session()
    for _ in range(demo.PER_IP_DAILY):
        demo.ask(session_id, "hello", IP)

    answer, error = demo.ask(session_id, "hello", OTHER_IP)

    assert error is None
    assert answer["reply"] == "fake answer"


def test_the_whole_demo_stops_when_the_days_quota_is_gone(fake_agent):
    session_id, _ = demo.start_session()
    demo._usage["date"] = demo._today()
    demo._usage["total"] = demo.GLOBAL_DAILY

    reply, error = demo.ask(session_id, "hello", IP)

    assert reply is None
    assert "quota" in error


def test_an_unknown_session_is_refused(fake_agent):
    reply, error = demo.ask("not-a-real-session", "hello", IP)

    assert reply is None
    assert "expired" in error


def test_an_overlong_message_is_refused_before_the_model_is_called(fake_agent):
    session_id, _ = demo.start_session()

    reply, error = demo.ask(session_id, "x" * 501, IP)

    assert reply is None
    assert fake_agent == []


# --- the approval gate, in the sandbox --------------------------------------

def test_a_write_action_waits_for_yes(fake_agent):
    session_id, _ = demo.start_session()
    chat_id = demo._sessions[session_id]["chat_id"]
    created = []

    approvals.propose(chat_id, "Create 'Gym'", lambda: created.append("Gym") or "ok")

    # Nothing has run yet, and the user is told so in text our code wrote.
    assert created == []
    answer, error = demo.ask(session_id, "yes", IP)

    assert created == ["Gym"]
    assert answer["reply"].startswith("Done:")


def test_anything_other_than_yes_cancels(fake_agent):
    session_id, _ = demo.start_session()
    chat_id = demo._sessions[session_id]["chat_id"]
    created = []

    approvals.propose(chat_id, "Create 'Gym'", lambda: created.append("Gym"))
    answer, error = demo.ask(session_id, "sure, go ahead", IP)

    assert created == []
    assert answer["reply"] == "Cancelled. Nothing was done."


def test_the_model_never_sees_the_approval_answer(fake_agent):
    session_id, _ = demo.start_session()
    chat_id = demo._sessions[session_id]["chat_id"]

    approvals.propose(chat_id, "Create 'Gym'", lambda: "ok")
    demo.ask(session_id, "yes", IP)

    assert fake_agent == []
