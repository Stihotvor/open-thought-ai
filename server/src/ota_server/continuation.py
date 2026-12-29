"""The rest of a reply that the speech cap cut, for the "continue" keyword (docs/protocol.md)."""

import time
from collections.abc import Callable, Sequence

from .hub.confirm_text import normalize

KEEP_S = 300.0  # seconds
CONTINUE_WORDS: dict[str, frozenset[str]] = {
    "en": frozenset({"continue"}),
    "pl": frozenset({"dalej"}),
    "uk": frozenset({"далі"}),
}


def is_continue(text: str, language: str) -> bool:
    """True only if the whole text is a continue word of the language, like a spoken yes."""
    return normalize(text) in CONTINUE_WORDS.get(language, frozenset())


class UnspokenText:
    """The unspoken text of the last reply, in memory only. One server has one device."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._texts: tuple[str, ...] = ()
        self._until = 0.0

    def keep(self, texts: Sequence[str]) -> None:
        self._texts, self._until = tuple(texts), self._clock() + KEEP_S

    def drop(self) -> None:
        self._texts = ()

    def get(self) -> tuple[str, ...]:
        """The kept text, or nothing when it is too old."""
        if self._clock() >= self._until:
            self.drop()
        return self._texts
