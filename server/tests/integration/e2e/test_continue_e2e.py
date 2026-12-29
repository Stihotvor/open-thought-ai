"""Long replies: the cap cuts them, and "continue" plays the rest (issue #134)."""

import pytest

from ota_server.protocol import SPEECH_CAP

from .fake_models import FakeModels
from .stack import Stack

# Three TTS calls: the first sentence, then two sentences too long to be merged.
SENTENCES = ["A fox came.", "It ran" + " on" * 80 + ".", "It slept" + " on" * 80 + "."]


@pytest.mark.slow  # the server plays 60 s of audio in real time
def test_continue_plays_the_rest_without_the_chat_model(server: Stack, models: FakeModels) -> None:
    models.replies.append(" ".join(SENTENCES))
    models.speech_seconds = 29  # per call: the cap cuts the third one
    with server.device() as device:
        first = device.ask()
        assert first.end["reason"] == "cap"
        assert len(first.audio) == SPEECH_CAP
        models.speech_seconds = 0.3
        models.spoken.clear()
        models.heard.extend(["Continue.", "Thank you."])
        assert device.ask().end["reason"] == "done"
        assert models.spoken_text() == SENTENCES[2]
        assert len(models.chats) == 1
        device.ask()  # any other words are a normal question
        assert len(models.chats) == 2


def test_continue_without_a_cut_reply_asks_the_chat_model(
    server: Stack, models: FakeModels
) -> None:
    models.heard.extend(["Tell me a story.", "Continue."])
    with server.device() as device:
        device.ask()
        assert device.ask().end["reason"] == "done"
    assert len(models.chats) == 2
