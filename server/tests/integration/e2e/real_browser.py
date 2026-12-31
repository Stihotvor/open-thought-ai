"""A Chromium tab on the server under test. It notes what a person would see in the console."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from playwright.sync_api import Browser, ConsoleMessage, Page, expect

from .stack import PASSWORD, Stack

TIMEOUT_MS = 10_000


@dataclass
class Tab:
    """`problems` holds console errors (CSP violations are among them) and script exceptions."""

    stack: Stack
    page: Page
    problems: list[str] = field(default_factory=list)

    def note(self, message: ConsoleMessage) -> None:
        if message.type in ("error", "warning"):
            self.problems.append(f"{message.text} {message.location['url']}")

    def open(self, path: str) -> None:
        self.page.goto(f"http://127.0.0.1:{self.stack.port}{path}")

    @property
    def path(self) -> str:
        return self.page.url.removeprefix(f"http://127.0.0.1:{self.stack.port}")

    def expect_path(self, path: str) -> None:
        expect(self.page).to_have_url(f"http://127.0.0.1:{self.stack.port}{path}")

    def press(self, button: str) -> None:
        self.page.get_by_role("button", name=button, exact=True).click()

    def menu(self, link: str) -> None:
        self.page.get_by_role("navigation").get_by_role("link", name=link, exact=True).click()

    def text(self) -> str:
        return self.page.get_by_role("main").inner_text()

    def login(self, password: str = PASSWORD) -> None:
        self.open("/login")
        self.page.get_by_label("Password").fill(password)
        self.press("Log in")


@contextmanager
def open_tab(browser: Browser, stack: Stack) -> Iterator[Tab]:
    with browser.new_context() as context:
        context.set_default_timeout(TIMEOUT_MS)
        tab = Tab(stack, context.new_page())
        context.on("console", tab.note)
        context.on("weberror", lambda error: tab.problems.append(str(error.error)))
        yield tab
