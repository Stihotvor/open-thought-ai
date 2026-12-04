"""QA cases for settings-db that need no other test file."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MOVED = ("OTA_LANGUAGE", "OTA_VOLUME", "OTA_TTS_VOICE")


def test_qa_029_deploy_files_drop_moved_vars() -> None:
    for name in (".env.example", "compose.yaml"):
        text = (ROOT / name).read_text()
        for var in MOVED:
            assert var not in text, f"{var} still in {name}"
