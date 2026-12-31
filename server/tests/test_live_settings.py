"""LiveSettings without a database: what the sessions, the pipeline and the device get."""

import asyncio
from dataclasses import replace
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from model_env import ENDPOINTS as ENV

from ota_server import gateway, live_settings
from ota_server.config import Settings
from ota_server.db.settings import DbSettings
from ota_server.db.voice_settings import DEFAULT_VOICE_SETTINGS, VoiceSettings, VoiceSettingsError
from ota_server.endpoints import load_roles
from ota_server.hub.confirm import Held
from ota_server.live_settings import LiveSettings
from ota_server.pipeline import VoicePipeline
from ota_server.protocol import BYTES_PER_SECOND
from ota_server.providers import ModelClient
from ota_server.session import DeviceSession, echo

OLD = replace(DEFAULT_VOICE_SETTINGS, source="db")


class Socket:
    def __init__(self, stuck: bool = False) -> None:
        self.sent: list[dict[str, Any]] = []
        self.stuck = stuck

    async def send_json(self, msg: dict[str, Any]) -> None:
        if self.stuck:
            await asyncio.Event().wait()
        self.sent.append(msg)


class Rig:
    """A server that runs with OLD, one connected device and a row to save."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, source: Any = echo) -> None:
        self.row: VoiceSettings | Exception = OLD
        monkeypatch.setattr(live_settings, "load_voice_settings", self.load)
        monkeypatch.setattr(live_settings, "model_env", lambda: ENV)
        monkeypatch.setattr(gateway, "slot", gateway.SessionSlot())
        app = FastAPI()
        self.state = app.state
        self.state.voice_settings, self.state.reply_source = OLD, source
        settings = Settings(device_id="test", device_token_sha256="0" * 64)
        self.live = LiveSettings(app, settings, cast(DbSettings, None))
        self.socket = Socket()
        self.session = self.connect(self.socket)

    def load(self, _settings: Any) -> VoiceSettings:
        if isinstance(self.row, Exception):
            raise self.row
        return self.row

    def connect(self, socket: Socket) -> DeviceSession:
        session = DeviceSession(cast(Any, socket), self.state.reply_source)
        gateway.slot.sessions.add(session)
        return session


def test_settings_wait_for_the_next_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        rig = Rig(monkeypatch)
        session = rig.session
        await session.start_listening()
        rig.row = replace(OLD, language="pl", volume=10, speech_cap_s=5)
        await rig.live.reload()
        assert rig.socket.sent[-1] == {"type": "settings.update", "volume": 10, "language": "pl"}
        assert session.hub.language == "en"  # this turn is open
        await session.start_listening()
        assert (session.hub.language, session.speech_cap) == ("pl", 5 * BYTES_PER_SECOND)

    asyncio.run(scenario())


def test_the_answer_to_a_confirm_question_keeps_the_language(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        rig = Rig(monkeypatch)
        session = rig.session
        await session.start_listening()
        session.hub.gate.hold(Held("device__set_volume", {"level": 1}, "c", session.turn))
        session.hub.gate.arm(session.turn)
        rig.row = replace(OLD, language="uk")
        await rig.live.reload()
        await session.start_listening()  # the answer
        assert session.hub.language == "en"
        await session.start_listening()
        assert session.hub.language == "uk"
        await session.close()

    asyncio.run(scenario())


def test_a_failed_read_keeps_the_running_values(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(monkeypatch)
    rig.row = VoiceSettingsError("cannot read settings")
    asyncio.run(rig.live.reload())
    assert rig.state.voice_settings is OLD
    assert rig.socket.sent == [] and rig.session.next_settings is None


def test_a_device_that_does_not_read_does_not_hold_the_save(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(live_settings, "SEND_S", 0.01)
    rig = Rig(monkeypatch)
    rig.connect(Socket(stuck=True))
    rig.row = replace(OLD, volume=10)
    asyncio.run(asyncio.wait_for(rig.live.reload(), 2))
    assert rig.socket.sent == [{"type": "settings.update", "volume": 10}]


def test_the_rest_of_a_cut_reply_goes_with_its_language(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> None:
        async with httpx.AsyncClient(trust_env=False) as http:
            client = ModelClient(load_roles(ENV), http)
            first = VoicePipeline(client, "en", "")
            rig = Rig(monkeypatch, first)
            first.unspoken.keep(["The rest."])
            rig.row = replace(OLD, voice="ola")
            await rig.live.reload()
            second = rig.state.reply_source
            assert (second.voice, second.unspoken.get()) == ("ola", ("The rest.",))
            assert second.client.buckets is client.buckets  # the rate limits go on
            rig.row = replace(OLD, language="pl")
            await rig.live.reload()
            assert rig.state.reply_source.unspoken.get() == ()
            assert first.language == "en"  # an open turn still uses it

    asyncio.run(scenario())
