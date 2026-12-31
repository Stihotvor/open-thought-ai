"""Applies the voice keys of the settings row while the server runs (issue #158).

The Settings page calls `reload` after each save. The connected device gets a changed volume or
language at once. The next turn uses the other values: an open turn, and the answer to an open
confirm question, keep theirs (session.py). A row edited by hand still needs a restart or a save.
"""

import asyncio
import contextlib
import logging

from fastapi import FastAPI

from . import gateway
from .agent import LANGUAGE_NAMES
from .config import Settings, model_env
from .db.settings import DbSettings
from .db.voice_settings import VoiceSettings, VoiceSettingsError, load_voice_settings
from .endpoints import voice_roles
from .pipeline import VoicePipeline, resolve_voice
from .protocol import BYTES_PER_SECOND
from .providers import ModelClient

log = logging.getLogger(__name__)

SEND_S = 2.0  # a device that does not read must not hold the save
PUSHED = ("volume", "language")  # the fields of settings.update (docs/protocol.md)


class LiveSettings:  # pylint: disable=too-few-public-methods
    """Reads the row again and hands it to the pipeline, the memory and the sessions."""

    def __init__(self, application: FastAPI, settings: Settings, db_settings: DbSettings) -> None:
        self._state = application.state  # voice_settings, reply_source and memory: what runs now
        self._settings = settings
        self._db = db_settings
        self._env = model_env()  # as at startup: a later edit of .env still needs a restart
        self._lock = asyncio.Lock()  # one at a time, so the newest row is applied last

    async def reload(self) -> None:
        """Apply the saved row. On a failure the old values stay, and the page says so."""
        async with self._lock:
            try:
                new = await asyncio.to_thread(load_voice_settings, self._db)
            except VoiceSettingsError as exc:
                log.error("settings not applied: %s", exc)
                return
            old: VoiceSettings = self._state.voice_settings
            self._apply(new)
            changes = {
                key: getattr(new, key) for key in PUSHED if getattr(new, key) != getattr(old, key)
            }
            log.info("settings applied: updated_at=%s", new.updated_at)
            if changes:
                await self._push({"type": "settings.update", **changes})

    def _apply(self, new: VoiceSettings) -> None:
        """No await in here: a device that connects gets all old or all new values."""
        source = self._state.reply_source
        if isinstance(source, VoicePipeline):
            client = source.client
            roles = voice_roles(self._env, new.language)  # a language can have its own TTS model
            source = source.with_voice(
                ModelClient(roles, client.http, client.buckets),
                new.language,
                resolve_voice(self._settings, new),
                new.system_prompt,
            )
            if source.memory is not None:
                source.memory.language = LANGUAGE_NAMES[new.language]
        self._state.reply_source = source
        self._state.voice_settings = new
        for session in gateway.slot.sessions:
            session.use_from_next_turn(source, new.language, new.speech_cap_s * BYTES_PER_SECOND)

    async def _push(self, message: dict[str, object]) -> None:
        for session in tuple(gateway.slot.sessions):
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(SEND_S):
                    await session.send_quietly(message)
