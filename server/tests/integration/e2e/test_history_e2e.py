"""Chat history: what the device heard shows on the History page (issue #133)."""

import html
import re

from ..pg_support import owner_exec
from .fake_models import FakeModels
from .stack import Stack

LINK = re.compile(r'href="(/history/[0-9a-f-]{36})"')


def conversations(server: Stack) -> list[str]:
    """The page text of each stored conversation, newest first."""
    with server.browser() as browser:
        browser.login()
        links = LINK.findall(browser.client.get("/history").text)
        return [html.unescape(browser.client.get(link).text) for link in links]


def test_a_connection_is_one_conversation(server: Stack, models: FakeModels) -> None:
    models.heard.extend(["Хто мій кіт?", "Where is Luna?", "Good night."])
    models.replies.extend(["Луна.", "On the sofa.", "Sleep well."])
    with server.device() as device:
        device.ask()
        device.ask()
    server.restart()  # history survives a restart
    with server.device() as device:
        device.ask()
    server.stop()  # the last turn is saved before the server ends
    server.start()
    newest, oldest = conversations(server)
    texts = ["Хто мій кіт?", "Луна.", "Where is Luna?", "On the sofa."]
    places = [oldest.index(text) for text in texts]
    assert places == sorted(places)
    assert "Good night." in newest and "Sleep well." in newest
    assert "truncated" not in newest + oldest


def test_an_interrupted_reply_is_marked(server: Stack, models: FakeModels) -> None:
    models.speech_seconds = 5
    with server.device() as device:
        turn = device.speak()
        device.listen(turn, until=("audio",))
        device.send(type="abort", turn=turn)
        device.listen(turn)
    server.restart()
    (page,) = conversations(server)
    assert "truncated" in page


def test_a_database_error_does_not_break_the_turn(server: Stack) -> None:
    owner_exec(server.instance, f"DROP TABLE {server.instance.schema}.turn")
    with server.device() as device:
        assert device.ask().end["reason"] == "done"
        assert device.ask().end["reason"] == "done"
    server.stop()
    assert "history turn not saved (ProgrammingError)" in server.log()
