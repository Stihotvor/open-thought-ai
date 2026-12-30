"""Turn deadline and per-language TTS voice (first-manual-test T9, D7)."""

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from fake_endpoint import make_client
from fakes import ENV, SPEECH, Endpoint, ToolChatEndpoint, tts_wav

from ota_server import pipeline as pipeline_module
from ota_server.config import Settings
from ota_server.hub.types import ToolCall, ToolOutcome
from ota_server.pipeline import VoicePipeline, resolve_voice
from ota_server.providers import new_turn_budget
from ota_server.ratelimit import TurnBudget

DIGEST = "0" * 64


@pytest.fixture(autouse=True)
def required(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", DIGEST)
    for name in ("TURN_DEADLINE_S", "TTS_VOICE_EN", "TTS_VOICE_PL", "TTS_VOICE_UK"):
        monkeypatch.delenv(f"OTA_{name}", raising=False)


def settings() -> Settings:
    return Settings()  # type: ignore[call-arg]


def spoken_voice(monkeypatch: pytest.MonkeyPatch, setting_voice: str, language: str) -> str:
    """Run a turn with the voice chosen the way main does, return the voice of speak."""
    voice = SimpleNamespace(voice=setting_voice, language=language)
    pipeline = VoicePipeline(
        make_client(Endpoint(), ENV),
        language,
        resolve_voice(settings(), voice),  # type: ignore[arg-type]
    )
    seen: list[str] = []
    real = pipeline.client.speak

    async def spy(text: str, voice_: str, budget: TurnBudget) -> bytes:
        seen.append(voice_)
        return await real(text, voice_, budget)

    monkeypatch.setattr(pipeline.client, "speak", spy)

    async def turn() -> None:
        async for _ in pipeline(SPEECH, ()):
            pass

    asyncio.run(turn())
    return seen[0]


def captured_deadline(pipeline: VoicePipeline, monkeypatch: pytest.MonkeyPatch) -> float:
    seen: list[float] = []
    real = new_turn_budget

    def spy(*args: Any, **kw: Any) -> TurnBudget:
        budget = real(*args, **kw)
        seen.append(budget.deadline_s)
        return budget

    monkeypatch.setattr(pipeline_module, "new_turn_budget", spy)

    async def turn() -> None:
        async for _ in pipeline(SPEECH, ()):
            pass

    asyncio.run(turn())
    return seen[0]


def test_default_deadline_8(monkeypatch: pytest.MonkeyPatch) -> None:
    assert settings().turn_deadline_s == 8.0
    assert new_turn_budget().deadline_s == 8.0
    pipeline = VoicePipeline(make_client(Endpoint(), ENV), "pl", "v")
    assert captured_deadline(pipeline, monkeypatch) == 8.0


def test_deadline_from_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_TURN_DEADLINE_S", "30")
    pipeline = VoicePipeline(
        make_client(Endpoint(), ENV), "pl", "v", deadline_s=settings().turn_deadline_s
    )
    assert captured_deadline(pipeline, monkeypatch) == 30.0


def test_empty_voice_uses_language_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_TTS_VOICE_PL", "pl_voice")
    assert resolve_voice(settings(), SimpleNamespace(voice="", language="pl")) == "pl_voice"  # type: ignore[arg-type]


def test_set_voice_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTA_TTS_VOICE_PL", "pl_voice")
    voice = SimpleNamespace(voice="my_voice", language="pl")
    assert resolve_voice(settings(), voice) == "my_voice"  # type: ignore[arg-type]


def test_each_language_env_en_pl_uk(monkeypatch: pytest.MonkeyPatch) -> None:
    for lang in ("en", "pl", "uk"):
        monkeypatch.setenv(f"OTA_TTS_VOICE_{lang.upper()}", f"{lang}_voice")
    for lang in ("en", "pl", "uk"):
        assert settings().voice_for(lang) == f"{lang}_voice"
    monkeypatch.setenv("OTA_TTS_VOICE_PL", "pl_voice")
    assert spoken_voice(monkeypatch, "", "pl") == "pl_voice"
    assert spoken_voice(monkeypatch, "my", "pl") == "my"


def test_no_env_voice_stays_empty() -> None:
    assert resolve_voice(settings(), SimpleNamespace(voice="", language="uk")) == ""  # type: ignore[arg-type]
    assert settings().voice_for("en") == ""


class Tools:
    def __init__(self) -> None:
        self.ran: list[ToolCall] = []

    def awaits_answer(self) -> bool:
        return False

    async def confirmation(self, text: str) -> str | None:
        return None

    def held_question(self) -> str | None:
        return None

    def list_tools(self) -> list[dict[str, Any]]:
        return [{"type": "function", "function": {"name": "device__set_volume"}}]

    async def run(self, call: ToolCall) -> ToolOutcome:
        self.ran.append(call)
        return ToolOutcome(True, "volume 30")


def test_tool_call_round_trip_with_fake_chat_endpoint() -> None:
    endpoint = ToolChatEndpoint([("device__set_volume", '{"level": 30}')], reply="Gotowe.")
    endpoint.tts = tts_wav(0.05)
    tools = Tools()
    pipeline = VoicePipeline(make_client(endpoint, ENV), "pl", "v")

    async def turn() -> None:
        async for _ in pipeline(SPEECH, (), tools=tools):
            pass

    asyncio.run(turn())
    assert [c.name for c in tools.ran] == ["device__set_volume"]
    assert tools.ran[0].args == {"level": 30}
    assert len(endpoint.chats) == 2
    roles = [m["role"] for m in endpoint.chats[1]]
    assert roles[-2:] == ["assistant", "tool"]
    assert endpoint.chats[1][-1]["content"] == "volume 30"
    assert endpoint.spoken == ["Gotowe."]
