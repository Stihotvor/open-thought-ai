"""The admin pages against the live server, and what they change for the device."""

import re

from ota_server.protocol import BYTES_PER_SECOND

from .fake_device import Device
from .fake_models import FakeModels
from .stack import TOKEN, Stack

PAGES = ["/", "/mcp", "/tools", "/settings", "/history", "/device", "/flasher"]
SHOWN_TOKEN = re.compile(r"<code>([^<]+)</code>")


def test_login_opens_every_page_and_logout_closes_them(server: Stack) -> None:
    with server.browser() as browser:
        for page in PAGES:
            assert browser.client.get(page).headers["location"] == "/login", page
        assert browser.login("wrong").status_code == 401
        assert browser.client.get("/").status_code == 303
        assert browser.login().status_code == 303
        for page in PAGES:
            assert browser.client.get(page).status_code == 200, page
        browser.submit("/", "/logout")
        assert browser.client.get("/").status_code == 303


def test_the_menu_links_every_page(server: Stack) -> None:
    """Issue #136."""
    with server.browser() as browser:
        browser.login()
        for page in PAGES:
            menu = browser.client.get(page).text.split("</nav>")[0]
            assert [link for link in PAGES if f'href="{link}"' not in menu] == [], page


def test_saved_settings_reach_the_device_after_a_restart(server: Stack, models: FakeModels) -> None:
    changes = {"language": "pl", "volume": "35", "voice": "ola", "system_prompt": "Be brief."}
    with server.browser() as browser:
        browser.login()
        assert browser.submit("/settings", "/settings", **changes).status_code == 303
        assert "Restart needed" in browser.client.get("/settings").text
    server.restart()
    with server.device() as device:
        assert (device.settings["language"], device.settings["volume"]) == ("pl", 35)
        assert device.ask().end["reason"] == "done"
    assert models.stt[0]["language"] == "pl"
    assert models.spoken[0]["voice"] == "ola"
    assert "Be brief." in models.chats[0]["messages"][0]["content"]


def refused(server: Stack, token: str) -> bool:
    with Device(server.port, token) as device:
        return device.close_code() == 4401


def test_a_new_device_token_replaces_the_old_one(server: Stack) -> None:
    with server.device() as device, server.browser() as browser:
        browser.login()
        shown = SHOWN_TOKEN.search(browser.submit("/device", "/device/token").text)
        assert shown is not None
        token = shown.group(1)
        assert device.close_code() == 1000
    for _ in range(2):  # now, and after a restart
        assert refused(server, TOKEN)
        with server.device(token) as device:
            assert device.ask().end["reason"] == "done"
        server.restart()


def test_the_saved_speech_cap_ends_a_long_reply(server: Stack, models: FakeModels) -> None:
    """Issue #135."""
    with server.browser() as browser:
        browser.login()
        browser.submit("/settings", "/settings", speech_cap_s="5")
    server.restart()
    models.speech_seconds = 7
    with server.device() as device:
        reply = device.ask()
    assert reply.end["reason"] == "cap"
    assert len(reply.audio) == 5 * BYTES_PER_SECOND
