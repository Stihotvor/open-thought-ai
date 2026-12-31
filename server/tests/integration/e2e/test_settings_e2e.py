"""Settings that the owner saves on the web page, with no server restart (issue #158)."""

from ..pg_support import owner_exec
from .fake_models import FakeModels, ToolRequest
from .stack import Stack

BANNER = "Restart needed"


def save(server: Stack, **changes: str) -> str:
    """Save the form. Returns the Settings page after it."""
    with server.browser() as browser:
        browser.login()
        assert browser.submit("/settings", "/settings", **changes).status_code == 303
        return browser.client.get("/settings").text


def test_a_new_volume_reaches_the_connected_and_the_next_device(server: Stack) -> None:
    with server.device() as device:
        assert device.settings["volume"] == 50
        assert BANNER not in save(server, volume="35")
        assert device.message("settings.update") == {"type": "settings.update", "volume": 35}
        save(server, volume="35", retention_days="30")  # the same volume is not sent again
        assert device.ask().end["reason"] == "done"
        assert device.updates == []
    with server.device() as device:
        assert device.settings["volume"] == 35


def test_the_next_turn_uses_the_saved_settings(stack: Stack, models: FakeModels) -> None:
    stack.env["OTA_TTS_MODEL_PL"] = "polish-model"
    stack.start()
    changes = {"language": "pl", "voice": "ola", "system_prompt": "Be brief."}
    with stack.device() as device:
        device.ask()
        assert BANNER not in save(stack, **changes)
        assert device.message("settings.update") == {"type": "settings.update", "language": "pl"}
        assert device.ask().end["reason"] == "done"
    assert [call["language"] for call in models.stt] == ["en", "pl"]
    assert [call["model"] for call in models.spoken] == ["tts-model", "polish-model"]
    assert models.spoken[1]["voice"] == "ola"
    prompt = models.chats[1]["messages"][0]["content"]
    assert "answer in Polish" in prompt and "Be brief." in prompt
    assert len(models.chats[1]["messages"]) == 4  # the talk goes on: it remembers turn 1


def test_an_open_turn_and_its_confirm_question_keep_the_language(
    server: Stack, models: FakeModels
) -> None:
    models.heard.extend(["Volume thirty.", "Yes.", "Dzień dobry."])
    models.replies.append(ToolRequest("device__set_volume", {"level": 30}))
    models.speech_seconds = 3  # the question still plays during the save
    with server.device() as device:
        turn = device.speak()
        device.listen(turn, until=("audio",))
        save(server, language="pl")
        assert device.listen(turn, until=("confirm.request",)).end["type"] == "confirm.request"
        assert device.updates == [{"type": "settings.update", "language": "pl"}]
        models.speech_seconds = 0.3
        device.ask()
        assert device.tool_calls == [("set_volume", {"level": 30})]
        assert models.spoken[-1]["input"] == "Done."
        device.ask()
    assert [call["language"] for call in models.stt] == ["en", "en", "pl"]


def test_a_row_edited_by_hand_is_named_until_a_save_applies_it(server: Stack) -> None:
    owner_exec(server.instance, f"UPDATE {server.instance.schema}.settings SET volume = 20")
    with server.browser() as browser:
        browser.login()
        assert f"<strong>{BANNER}</strong>: volume." in browser.client.get("/settings").text
    assert BANNER not in save(server, volume="20")
    with server.device() as device:
        assert device.settings["volume"] == 20
