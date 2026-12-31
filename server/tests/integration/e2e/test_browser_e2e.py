"""The admin pages in Chromium (issue #157): headers, cookies, CSP and forms as a real browser
handles them. The httpx tests set Origin themselves and run no CSP, so they cannot see this.

Every test also fails on a console error or warning that it does not expect (the `tab` fixture).
"""

import signal

from playwright.sync_api import expect
from sqlalchemy import text

from ota_server.db.engine import connect
from ota_server.db.voice_settings import MAX_PROMPT_CHARS

from .fake_mcp import SECRET
from .real_browser import Tab
from .stack import PASSWORD, TOKEN, Stack
from .test_admin_e2e import refused

MENU = {  # link: (path, heading)
    "Status": ("/", "Status"),
    "MCP servers": ("/mcp", "MCP servers"),
    "Tools": ("/tools", "Tools"),
    "Settings": ("/settings", "Settings"),
    "Device": ("/device", "Device"),
    "History": ("/history", "History"),
    "Flasher": ("/flasher", "Flasher"),
}


def let_the_password_check_expire(stack: Stack) -> None:
    assert stack.process is not None and stack.app == "late_clock:app"
    stack.process.send_signal(signal.SIGUSR1)


def confirm_password(tab: Tab) -> None:
    expect(tab.page.get_by_role("heading", name="Confirm password")).to_be_visible()
    tab.page.get_by_label("Password").fill(PASSWORD)
    tab.press("Confirm")


def test_login_and_logout(server: Stack, tab: Tab) -> None:
    tab.open("/settings")
    tab.expect_path("/login")
    tab.login()
    tab.expect_path("/")
    (cookie,) = tab.page.context.cookies()
    assert (cookie["name"], cookie["httpOnly"], cookie["sameSite"]) == (
        "ota_session",
        True,
        "Strict",
    )
    tab.press("Log out")
    tab.expect_path("/login")
    assert tab.page.context.cookies("http://127.0.0.1/") == []
    tab.page.go_back()  # the browser keeps no copy of a page
    tab.expect_path("/login")


def test_a_wrong_password(server: Stack, tab: Tab) -> None:
    tab.login("wrong")
    expect(tab.page.get_by_role("alert")).to_have_text("Invalid password")
    (problem,) = tab.problems
    assert "401" in problem
    tab.problems.clear()
    tab.open("/")
    tab.expect_path("/login")
    tab.login()
    tab.expect_path("/")


def test_every_menu_page_opens_with_no_console_error(server: Stack, tab: Tab) -> None:
    with server.device() as device:
        device.ask()
    tab.login()
    links = tab.page.get_by_role("navigation").get_by_role("link").all_inner_texts()
    assert links == list(MENU)
    for link, (path, heading) in MENU.items():
        tab.menu(link)
        tab.expect_path(path)
        expect(tab.page.get_by_role("heading", level=1)).to_have_text(heading)
        # The CSP lets the stylesheet in.
        expect(tab.page.locator("body")).to_have_css("font-family", "sans-serif")
        assert tab.problems == [], path


def test_the_flasher_scripts_run(server: Stack, tab: Tab) -> None:
    tab.login()
    tab.menu("Flasher")
    hint = tab.page.get_by_text('Choose "Erase device"')
    expect(hint).to_be_hidden()
    tab.page.get_by_label("Erase first").check()
    expect(hint).to_be_visible()
    expect(tab.page.get_by_text("Web Serial missing")).to_be_hidden()
    expect(tab.page.get_by_role("button", name="Connect")).to_be_visible()


def test_saving_settings(server: Stack, tab: Tab) -> None:
    page = tab.page
    prompt = ("Відповідай коротко.\n" * MAX_PROMPT_CHARS)[:MAX_PROMPT_CHARS]
    tab.login()
    tab.menu("Settings")
    page.get_by_label("language").select_option("uk")
    page.get_by_label("voice").fill("Оля")
    page.get_by_label("volume").fill("35")
    page.get_by_label("system_prompt").fill(prompt)
    tab.press("Save")
    expect(page.get_by_text(f"{MAX_PROMPT_CHARS} characters now")).to_be_visible()  # saved
    expect(page.get_by_text("Restart needed")).to_have_count(0)  # applied while running
    tab.expect_path("/settings")
    tab.press("Save")  # the form as the page shows it changes nothing
    expect(page.get_by_label("language")).to_have_value("uk")
    expect(page.get_by_label("voice")).to_have_value("Оля")
    expect(page.get_by_label("volume")).to_have_value("35")
    with connect(server.instance.app) as conn:
        assert conn.execute(text("SELECT system_prompt FROM settings")).scalar_one() == prompt


def test_a_new_device_token_needs_a_recent_password(stack: Stack, tab: Tab) -> None:
    stack.app = "late_clock:app"
    stack.start()
    tab.login()
    let_the_password_check_expire(stack)
    with stack.device() as device:
        tab.menu("Device")
        tab.press("Regenerate device token")
        confirm_password(tab)
        tab.expect_path("/device")
        assert not refused(stack, TOKEN)  # the password alone changes nothing
        tab.press("Regenerate device token")
        token = tab.page.locator("code").inner_text()
        assert device.close_code() == 1000
    assert refused(stack, TOKEN)
    with stack.device(token) as device:
        assert device.ask().end["reason"] == "done"


def test_forget_everything(server: Stack, tab: Tab) -> None:
    with server.device() as device:
        device.ask()
    tab.login()
    tab.menu("History")
    tab.page.get_by_role("listitem").get_by_role("link").click()
    expect(tab.page.get_by_text("Hi, nice to meet you.")).to_be_visible()
    tab.page.get_by_role("link", name="Back to history").click()
    tab.press("Forget everything")  # the browser asks for the tick and sends nothing
    expect(tab.page.locator("input[name=confirm]:invalid")).to_be_visible()
    expect(tab.page.get_by_role("listitem")).to_have_count(1)
    tab.page.get_by_label("delete all conversations and facts").check()
    tab.press("Forget everything")
    expect(tab.page.get_by_text("No conversations yet")).to_be_visible()
    tab.expect_path("/history")


def test_an_mcp_server_from_add_to_remove(stack: Stack, tab: Tab, mcp_url: str) -> None:
    stack.app = "late_clock:app"
    stack.env.update(OTA_MCP_ALLOWED_HOSTS="127.0.0.1", MCP_SECRET_HOME=SECRET)
    stack.start()
    page = tab.page
    tab.login()
    tab.menu("MCP servers")
    page.get_by_label("Name (letters").fill("home")
    page.get_by_label("URL").fill(mcp_url)
    # Two lines: a browser posts them with CRLF.
    page.get_by_label("Secret headers").fill("Authorization: MCP_SECRET_HOME\n")
    tab.press("Add")
    expect(page.get_by_role("heading", level=1)).to_have_text("MCP server home")
    server_path = tab.path

    tab.press("Check tools")
    page.get_by_label("Allow echo", exact=True).check()
    page.get_by_label("Run echo without asking").check()
    tab.press("Save tools")
    expect(page.get_by_text("echo (runs without asking)")).to_be_visible()
    expect(page.get_by_text("Restart needed")).to_be_visible()

    page.get_by_label("Timeout in seconds").fill("20")
    tab.press("Save")
    expect(page.get_by_label("Timeout in seconds")).to_have_value("20")
    expect(page.get_by_text("echo (runs without asking)")).to_be_visible()  # same URL
    tab.press("Turn off")
    expect(page.get_by_text("State: off")).to_be_visible()
    tab.press("Turn on")
    expect(page.get_by_role("button", name="Turn off")).to_be_visible()

    stack.restart()
    tab.login()
    tab.menu("Tools")
    expect(page.get_by_role("cell", name="home__echo")).to_be_visible()

    let_the_password_check_expire(stack)
    tab.open(server_path)
    expect(page.get_by_role("button", name="Remove server")).to_have_count(0)
    page.get_by_role("link", name="Enter the admin password again").click()
    confirm_password(tab)
    tab.expect_path(server_path)
    tab.press("Remove server")
    tab.expect_path("/mcp")
    expect(page.get_by_text("No MCP servers configured")).to_be_visible()


def test_a_refused_mcp_address_keeps_the_form(server: Stack, tab: Tab) -> None:
    tab.login()
    tab.menu("MCP servers")
    tab.page.get_by_label("Name (letters").fill("home")
    tab.page.get_by_label("URL").fill("https://127.0.0.1/mcp")
    tab.press("Add")
    expect(tab.page.get_by_role("alert")).to_contain_text("blocked address (loopback)")
    expect(tab.page.get_by_label("URL")).to_have_value("https://127.0.0.1/mcp")
    (problem,) = tab.problems
    assert "422" in problem
    tab.problems.clear()
