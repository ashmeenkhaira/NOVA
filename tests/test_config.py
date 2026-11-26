"""config.py: the settings a new user must supply, and the ones they must not.

MY_CHAT_ID used to be required. A Telegram chat id is an obscure thing to demand
before someone can run anything, and nothing outside this machine needs it - the
bot and the web both take identity from the request. So it is optional, and these
tests pin that it stays optional.
"""
import pytest

import accounts
import config
import demo


def test_leaving_my_chat_id_out_is_allowed():
    my_chat_id, local_chat_id = config.resolve_chat_ids("")

    assert my_chat_id is None
    assert local_chat_id == config.LOCAL_CHAT_ID_DEFAULT


def test_setting_it_makes_local_tools_act_as_that_chat():
    """The point of setting it: the terminal and your phone share one memory."""
    assert config.resolve_chat_ids("5551234") == (5551234, 5551234)


def test_a_chat_id_that_is_not_a_number_fails_loudly():
    with pytest.raises(RuntimeError, match="whole number"):
        config.resolve_chat_ids("not-a-number")


def test_the_default_cannot_be_mistaken_for_a_demo_or_a_web_account():
    """Four identity spaces share one integer column. They must not overlap."""
    default = config.LOCAL_CHAT_ID_DEFAULT

    assert default < 0                                   # never a Telegram user id
    assert default > demo.DEMO_CHAT_ID_BASE              # clear of the sandboxes
    assert not accounts.is_web_account(default)          # clear of web accounts


def test_a_missing_chat_id_does_not_import_the_legacy_token(monkeypatch, tmp_path):
    """The old token.json belonged to the owner. With no owner configured there
    is nobody to import it for, and it must not land on some other chat."""
    import google_auth
    import tokens

    legacy = tmp_path / "token.json"
    legacy.write_text('{"token": "old"}')
    monkeypatch.setattr(google_auth, "LEGACY_TOKEN_FILE", legacy)
    monkeypatch.setattr(config, "MY_CHAT_ID", None)

    google_auth._import_legacy_token(config.LOCAL_CHAT_ID_DEFAULT)

    assert tokens.has_token(config.LOCAL_CHAT_ID_DEFAULT) is False


# --- the Telegram token -----------------------------------------------------

def test_the_bot_refuses_to_start_without_a_token_and_says_what_still_works(monkeypatch):
    """Only bot.py needs the token, so only bot.py insists on it - and the error
    points at the three entry points that do not."""
    import bot

    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", None)

    with pytest.raises(SystemExit) as raised:
        bot.main()

    message = str(raised.value)
    assert "TELEGRAM_BOT_TOKEN" in message
    assert "agent.py" in message
