"""Chat history: what the device heard shows on the History page (issue #133)."""

import html
import re

from ..pg_support import owner_exec
from .fake_models import Failure, FakeModels, ToolRequest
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


def test_a_question_without_an_answer_shows_its_error_code(
    server: Stack, models: FakeModels
) -> None:
    models.heard.extend(["Where is Luna?", Failure(500)])  # the second turn has no question
    models.replies.append(Failure(500))
    with server.device() as device:
        assert device.ask().end["code"] == "llm_failed"
        assert device.ask().end["code"] == "stt_failed"
        assert device.ask().end["reason"] == "done"
    assert "Luna" not in str(models.chats[1]["messages"])  # not in the memory of the model
    server.restart()
    (page,) = conversations(server)
    assert "Where is Luna?" in page
    assert page.count("No answer:</strong> llm_failed") == 1
    assert "stt_failed" not in page


def test_an_answer_shows_its_response_time_model_and_tools(
    server: Stack, models: FakeModels
) -> None:
    models.replies.extend([ToolRequest("device__get_status", {}), "All good."])
    with server.device() as device:
        device.on_tool = lambda _name, _args: {"note": "PRIVATE"}
        device.ask()
    server.restart()
    (page,) = conversations(server)
    assert re.search(r"First sound after \d+\.\d s", page)
    assert "Model: chat-model" in page
    assert "Tools: device__get_status (ok)" in page
    assert "PRIVATE" not in page


def test_a_database_error_does_not_break_the_turn(server: Stack, models: FakeModels) -> None:
    owner_exec(server.instance, f"DROP TABLE {server.instance.schema}.turn")
    with server.device() as device:
        assert device.ask().end["reason"] == "done"
        models.replies.append(Failure(500))
        assert device.ask().end["code"] == "llm_failed"
        assert device.ask().end["reason"] == "done"
    server.stop()
    assert "history turn not saved (ProgrammingError)" in server.log()
