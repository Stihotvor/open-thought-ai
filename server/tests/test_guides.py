"""Guides: the user guide exists, is linked first, and names real files, services and variables."""

import re
from pathlib import Path

import pytest
import yaml

from ota_server.config import Settings

ROOT = Path(__file__).resolve().parents[2]
GUIDES = ROOT / "docs" / "guides"
USER_GUIDE = GUIDES / "user-guide.md"
WEB_UI = GUIDES / "web-ui.md"
SPEECH = GUIDES / "speech-server.md"
CHANGED_DOCS = (
    ROOT / "README.md",
    ROOT / "docs" / "delivery-plan.md",
    ROOT / "docs" / "security.md",
    USER_GUIDE,
    WEB_UI,
    GUIDES / "db-setup.md",
    GUIDES / "backup.md",
    SPEECH,
)
NEW_VARS = (
    "OTA_WEB_TRUSTED_PROXIES",
    "OTA_WEB_LOGIN_GLOBAL_LIMIT",
    "OTA_TURN_DEADLINE_S",
    "OTA_TTS_VOICE_EN",
    "OTA_TTS_VOICE_PL",
    "OTA_TTS_VOICE_UK",
)


def _all_guides_text() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(GUIDES.glob("*.md")))


def _compose() -> dict[str, dict[str, object]]:
    data = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    services: dict[str, dict[str, object]] = data["services"]
    return services


def test_user_guide_exists() -> None:
    text = USER_GUIDE.read_text(encoding="utf-8")
    for name in ("scripts/setup.sh", "docker compose up", "/flasher", "ota-admin-unlock"):
        assert name in text, name


def test_readme_links_user_guide_first() -> None:
    links = re.findall(r"\]\(([^)]*docs/guides/[^)]*)\)", (ROOT / "README.md").read_text())
    assert links[0] == "docs/guides/user-guide.md"
    assert "design phase" not in (ROOT / "README.md").read_text()


def test_guides_name_new_env_vars() -> None:
    text = _all_guides_text()
    for name in NEW_VARS:
        assert name in text, name


def test_break_glass_documented() -> None:
    assert "docker compose exec server ota-admin-unlock" in USER_GUIDE.read_text()
    scripts = (ROOT / "server" / "pyproject.toml").read_text()
    assert "ota-admin-unlock =" in scripts


def test_user_guide_commands_exist() -> None:
    assert (ROOT / "scripts" / "setup.sh").is_file()
    scripts = (ROOT / "server" / "pyproject.toml").read_text()
    text = USER_GUIDE.read_text()
    for cmd in re.findall(r"`(ota-[a-z-]+)`", text):
        assert f"{cmd} =" in scripts, cmd


def test_guide_services_exist_in_compose() -> None:
    services = _compose()
    text = USER_GUIDE.read_text()
    for name in re.findall(r"docker compose (?:logs|restart|run --rm|exec) ([a-z-]+)", text):
        assert name in services, name
    for name in ("postgres", "db-setup", "migrate", "firmware", "server", "speaches", "llm"):
        assert f"`{name}`" in text, name


def test_guide_env_vars_exist_in_env_example_or_config() -> None:
    env = (ROOT / ".env.example").read_text()
    settings_fields = {f"OTA_{n}".upper() for n in Settings.model_fields}
    known = (
        set(re.findall(r"^#?\s*(OTA_[A-Z_]+)=", env, re.M))
        | settings_fields
        | {"OTA_PORT", "OTA_LOCAL_CHAT_HF", "OTA_MODEL_BASE_URL", "OTA_MODEL_KEY"}
        | {"OTA_SPEACHES_CPUS", "OTA_SPEACHES_MEM", "OTA_LLM_CPUS", "OTA_LLM_MEM"}
    )
    for path in (USER_GUIDE, SPEECH, WEB_UI):
        for name in set(re.findall(r"\b(OTA_[A-Z_0-9]+)\b", path.read_text())):
            if name.endswith("_") or name in {"OTA_TTS_VOICE", "OTA_ADMIN_DATABASE_URL"}:
                continue
            if re.fullmatch(r"OTA_(CHAT|STT|TTS|EMBEDDINGS)_(KEY|BASE_URL|MODEL|RATE|BURST)", name):
                continue
            assert name in known or f"{name}=" in env, (path.name, name)


def _recipe_values() -> dict[str, str]:
    match = re.search(r"```env recipe\n(.*?)```", WEB_UI.read_text(), re.S)
    assert match, "no proxy recipe block"
    pairs = (line.split("=", 1) for line in match.group(1).splitlines() if "=" in line)
    return {k: v for k, v in pairs}


def test_proxy_recipe_matches_config(monkeypatch: pytest.MonkeyPatch) -> None:
    values = _recipe_values()
    monkeypatch.chdir(ROOT / "docs")  # no env file is read
    monkeypatch.setenv("OTA_DEVICE_ID", "test")
    monkeypatch.setenv("OTA_DEVICE_TOKEN_SHA256", "0" * 64)
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    settings = Settings()  # type: ignore[call-arg]  # values come from the environment
    assert {str(n.network_address) for n in settings.trusted_proxies} == {
        values["OTA_WEB_TRUSTED_PROXIES"]
    }
    assert settings.web_login_global_limit == int(values["OTA_WEB_LOGIN_GLOBAL_LIMIT"])


def test_budget_table_in_docs_matches_compose() -> None:
    services = _compose()
    expected = {
        "server": (0.5, 256),
        "postgres": (0.3, 256),
        "speaches": (1.5, 1536),
        "llm": (3.0, 3584),
    }
    compose_text = (ROOT / "compose.yaml").read_text()
    for name, (cpus, mem) in expected.items():
        assert name in services
        assert re.search(rf"\|\s*{name}\s*\|\s*{cpus}\s*\|\s*{mem}\s*\|", compose_text), name
    for path in (SPEECH, USER_GUIDE):
        text = path.read_text()
        for name, (cpus, mem) in expected.items():
            assert re.search(rf"\|\s*{name}\s*\|\s*{cpus}\s*\|\s*{mem}\s*\|", text), (
                path.name,
                name,
            )
        assert re.search(r"\|\s*total\s*\|\s*5\.3\s*\|\s*5632\s*\|", text), path.name
        assert "0.8 CPU" in text and "512 MB" in text, path.name


def test_relative_links_exist() -> None:
    for path in CHANGED_DOCS:
        text = path.read_text(encoding="utf-8")
        for target in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", text):
            if re.match(r"[a-z]+:", target):
                continue
            assert (path.parent / target).exists(), (path.name, target)


def test_third_party_lists_flasher_files() -> None:
    text = (ROOT / "THIRD_PARTY.md").read_text(encoding="utf-8")
    assert "esp-web-tools" in text and "Apache-2.0" in text
    vendor = ROOT / "server" / "src" / "ota_server" / "web" / "static" / "vendor" / "esp-web-tools"
    for file in vendor.glob("*.js"):
        assert file.name in text, file.name
