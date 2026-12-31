""" "Forget everything" on the History page, against the live server."""

from sqlalchemy import text

from ota_server.db.engine import connect

from .fake_models import Failure, FakeModels
from .stack import Browser, Stack


def forget(browser: Browser) -> None:
    response = browser.submit("/history", "/history/forget", confirm="yes")
    assert (response.status_code, response.headers["location"]) == (303, "/history")


def stored(server: Stack) -> list[str]:
    with connect(server.instance.app) as connection:
        return list(connection.execute(text("SELECT content FROM turn ORDER BY id")).scalars())


def test_forget_clears_the_database_and_the_memory_of_the_connected_device(
    server: Stack, models: FakeModels
) -> None:
    models.heard.extend(["My cat is Luna.", "Who is my cat?"])
    with server.device() as device, server.browser() as browser:
        device.ask()
        browser.login()
        forget(browser)
        assert "No conversations yet" in browser.client.get("/history").text
        assert device.ask().end["reason"] == "done"  # the device stays connected
    assert "Luna" not in str(models.chats[1]["messages"])
    server.stop()  # saves the last turn
    assert stored(server) == ["Who is my cat?", "Hi, nice to meet you."]
    with connect(server.instance.app) as connection:
        sql = "SELECT detail FROM admin_audit WHERE event = 'history_deleted'"
        assert connection.execute(text(sql)).scalars().all() == [{"deleted": 1}]


def test_forget_deletes_failed_turns(server: Stack, models: FakeModels) -> None:
    models.replies.append(Failure(500))
    with server.device() as device, server.browser() as browser:
        browser.login()
        assert device.ask().end["code"] == "llm_failed"
        forget(browser)
    server.stop()
    assert stored(server) == []


def test_a_reply_that_plays_during_forget_is_not_stored(server: Stack, models: FakeModels) -> None:
    models.speech_seconds = 2
    with server.device() as device, server.browser() as browser:
        browser.login()
        turn = device.speak()
        device.listen(turn, until=("audio",))
        forget(browser)
        assert device.listen(turn).end["reason"] == "done"
        device.ask()
    assert len(models.chats[1]["messages"]) == len(models.chats[0]["messages"])
    server.stop()
    assert len(stored(server)) == 2  # the second turn only


def test_forget_drops_the_text_kept_for_continue(server: Stack, models: FakeModels) -> None:
    with server.browser() as browser:
        browser.login()
        browser.submit("/settings", "/settings", speech_cap_s="5")
    server.restart()
    models.speech_seconds = 6
    models.heard.extend(["Tell me a story.", "Continue."])
    with server.device() as device, server.browser() as browser:
        assert device.ask().end["reason"] == "cap"
        browser.login()
        forget(browser)
        models.speech_seconds = 0.3
        device.ask()
    assert len(models.chats) == 2  # the chat model answers, not the kept text
