"""Voice turns from the device to the models and back."""

import pytest

from ..pg_support import owner_exec
from .fake_device import LOUD, SILENCE, Device
from .fake_models import DEFAULT_HEARD, DEFAULT_REPLY, Failure, FakeModels
from .stack import TOKEN, Stack

FULL_TURN = ["thinking", "transcript", "speaking", "reply.start", "reply.end"]


def test_one_voice_turn(server: Stack, models: FakeModels) -> None:
    with server.device() as device:
        reply = device.ask()
    assert reply.flow == FULL_TURN
    assert reply.transcript == DEFAULT_HEARD
    assert reply.end["reason"] == "done"
    assert len(reply.audio) == len(models.tts_pcm())  # the server may raise the volume
    # The models got the device's own audio and words.
    assert LOUD * 100 in models.stt_audio[0]
    question = models.chats[0]["messages"][-1]
    assert question["role"] == "user"
    clock, _, words = question["content"].partition("\n")
    assert clock.startswith("[Clock: ") and clock.endswith(", UTC]")
    assert words == DEFAULT_HEARD
    assert models.spoken_text() == DEFAULT_REPLY


@pytest.mark.parametrize(
    ("language", "name", "heard", "answer"),
    [
        ("en", "English", "What time is it?", "It is noon."),
        ("pl", "Polish", "Która jest godzina?", "Jest południe."),
        ("uk", "Ukrainian", "Котра година?", "Зараз полудень."),
    ],
)
def test_each_language(
    stack: Stack, models: FakeModels, language: str, name: str, heard: str, answer: str
) -> None:
    update = f"UPDATE {stack.instance.schema}.settings SET language = '{language}'"
    owner_exec(stack.instance, update)
    stack.start()
    models.heard.append(heard)
    models.replies.append(answer)
    with stack.device() as device:
        reply = device.ask()
        assert device.settings["language"] == language
    assert reply.transcript == heard
    assert reply.end["reason"] == "done"
    assert models.stt[0]["language"] == language
    assert f"answer in {name}" in models.chats[0]["messages"][0]["content"]
    assert models.spoken_text() == answer


def test_chat_remembers_the_last_turn(server: Stack, models: FakeModels) -> None:
    models.heard.extend(["My cat is Luna.", "Who is my cat?"])
    models.replies.extend(["Nice name.", "Luna."])
    with server.device() as device:
        device.ask()
        device.ask()
    question = models.chats[1]["messages"][-1]["content"]
    assert [m["content"] for m in models.chats[1]["messages"][1:]] == [
        "My cat is Luna.",
        "Nice name.",
        question,
    ]
    assert question.endswith("]\nWho is my cat?")


def test_barge_in_stops_the_reply_and_starts_a_new_turn(server: Stack, models: FakeModels) -> None:
    models.speech_seconds = 5
    with server.device() as device:
        first = device.speak()
        device.listen(first, until=("audio",))
        device.send(type="abort", turn=first)
        rest = device.listen(first)
        assert rest.end == {"type": "reply.end", "turn": first, "reason": "abort"}
        models.speech_seconds = 0.3
        second = device.ask()
    assert second.turn == first + 1
    assert second.end["reason"] == "done"
    assert len(second.audio) == len(models.tts_pcm())  # nothing left of the first reply


def test_silence_reaches_no_model(server: Stack, models: FakeModels) -> None:
    with server.device() as device:
        reply = device.ask(sample=SILENCE)
        assert reply.end == {"type": "error", "turn": reply.turn, "code": "no_speech"}
        assert not (models.stt or models.chats or models.spoken)
        assert device.ask().end["reason"] == "done"


@pytest.mark.parametrize(
    ("role", "code"), [("stt", "stt_failed"), ("chat", "llm_failed"), ("tts", "tts_failed")]
)
def test_a_failed_model_ends_only_its_turn(
    server: Stack, models: FakeModels, role: str, code: str
) -> None:
    match role:
        case "stt":
            models.heard.append(Failure(500))
        case "chat":
            models.replies.append(Failure(500))
        case _:
            models.voice_failures.append(Failure(500))
    with server.device() as device:
        reply = device.ask()
        assert reply.end == {"type": "error", "turn": reply.turn, "code": code}
        assert device.ask().end["reason"] == "done"


def test_reconnect_after_a_lost_connection(server: Stack, models: FakeModels) -> None:
    models.speech_seconds = 5
    with server.device() as device:
        device.listen(device.speak(), until=("audio",))
        device.ws.socket.close()  # Wi-Fi is gone in the middle of a reply
    models.speech_seconds = 0.3
    with server.device() as device:
        assert device.ask().end["reason"] == "done"


def test_a_new_connection_replaces_the_old_one(server: Stack) -> None:
    with server.device() as old, server.device() as new:
        assert old.close_code() == 4000
        assert new.ask().end["reason"] == "done"


def test_a_wrong_token_is_refused(server: Stack) -> None:
    with Device(server.port, "not-the-token") as device:
        assert device.close_code() == 4401


def test_an_unknown_protocol_version_is_refused(server: Stack) -> None:
    with Device(server.port, TOKEN) as device:
        device.send(type="hello", proto=2, fw="e2e", device_id="e2e")
        assert device.close_code() == 4426
