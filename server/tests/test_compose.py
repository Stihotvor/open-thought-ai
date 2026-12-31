"""Compose lint: hardening, secret split, startup order, local models and the budget table."""

import ipaddress
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from ota_server import setup_defaults as d

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "compose.yaml"
ONE_SHOT = {"db-setup", "migrate", "firmware", "speaches-models"}
OPTIONAL = {"backup"}  # its cost is in the text below the budget table
SUBNET = ipaddress.ip_network("172.29.77.0/24")


def _load() -> dict[str, Any]:
    data = yaml.safe_load(COMPOSE.read_text())
    assert isinstance(data, dict)
    return data


def _services() -> dict[str, dict[str, Any]]:
    services: dict[str, dict[str, Any]] = _load()["services"]
    return services


def _hardened() -> dict[str, dict[str, Any]]:
    return {n: s for n, s in _services().items() if n != "postgres-test"}


def _env_paths(service: dict[str, Any]) -> list[str]:
    raw = service.get("env_file", [])
    items = [raw] if isinstance(raw, (str, dict)) else raw
    return [i["path"] if isinstance(i, dict) else i for i in items]


def _env_keys(path: Path) -> set[str]:
    keys = set()
    for line in path.read_text().splitlines():
        if line.strip() and not line.startswith("#") and "=" in line:
            keys.add(line.split("=", 1)[0])
    return keys


def _default(value: Any) -> float:
    """The number in `${NAME:-default}` or a plain number."""
    match = re.fullmatch(r"\$\{[A-Z_]+:-([0-9.]+)[a-z]*\}", str(value))
    return float(match.group(1) if match else value)


def _mem_mb(value: Any) -> float:
    match = re.fullmatch(r"(?:\$\{[A-Z_]+:-)?([0-9.]+)([mg])\}?", str(value))
    assert match, value
    return float(match.group(1)) * (1024 if match.group(2) == "g" else 1)


def _depends(service: dict[str, Any]) -> dict[str, str]:
    deps = service.get("depends_on", {})
    return {k: v["condition"] for k, v in deps.items()}


def test_every_service_hardened() -> None:
    for name, svc in _hardened().items():
        assert svc.get("read_only") is True, name
        assert svc.get("cap_drop") == ["ALL"], name
        assert "no-new-privileges:true" in svc.get("security_opt", []), name
        for key in ("cpus", "mem_limit", "pids_limit"):
            assert key in svc, f"{name} lacks {key}"


def test_server_has_no_owner_or_admin_url() -> None:
    server = _services()["server"]
    assert _env_paths(server) == [".env"]
    forbidden = _env_keys(ROOT / ".env.migrate.example") | _env_keys(ROOT / ".env.setup.example")
    forbidden -= _env_keys(ROOT / ".env.example")
    assert "OTA_ADMIN_DATABASE_URL" in forbidden
    assert not forbidden & set(server.get("environment", {}))


def test_env_files_are_optional_for_config() -> None:
    for name, svc in _services().items():
        raw = svc.get("env_file", [])
        for item in [raw] if isinstance(raw, (str, dict)) else raw:
            assert isinstance(item, dict) and item.get("required") is False, name


def test_postgres_publishes_no_port() -> None:
    assert "ports" not in _services()["postgres"]


def test_depends_on_chain() -> None:
    s = _services()
    assert _depends(s["server"]) == {
        "migrate": "service_completed_successfully",
        "firmware": "service_completed_successfully",
    }
    assert _depends(s["migrate"]) == {"db-setup": "service_completed_successfully"}
    assert _depends(s["db-setup"]) == {"postgres": "service_healthy"}
    assert "healthcheck" in s["postgres"]
    assert s["db-setup"]["command"] == ["ota-db-setup"]
    assert s["db-setup"]["restart"] == "no"
    assert _env_paths(s["migrate"]) == [".env.migrate"]
    assert _env_paths(s["db-setup"]) == [".env.setup"]


def test_server_mounts() -> None:
    server = _services()["server"]
    assert "firmware-out:/firmware:ro" in server["volumes"]
    assert any(str(t).startswith("/run/ota:") and "uid=10001" in str(t) for t in server["tmpfs"])
    assert "mode=0700" in str(server["tmpfs"])


def test_local_services_have_static_ips_and_profile() -> None:
    data = _load()
    cfg = data["networks"]["ota"]["ipam"]["config"][0]
    assert cfg["subnet"] == str(SUBNET)
    assert cfg["gateway"] == d.GATEWAY_IP
    for name, ip in (("speaches", d.SPEACHES_IP), ("llm", d.LLM_IP)):
        svc = data["services"][name]
        assert svc["profiles"] == ["local"]
        assert svc["networks"]["ota"]["ipv4_address"] == ip
        assert ipaddress.ip_address(ip) in SUBNET


def test_speaches_installs_models_through_the_api() -> None:
    """speaches 0.8.3 ignores PRELOAD_MODELS, and its downloader writes next to the hub cache."""
    s = _services()
    assert "PRELOAD_MODELS" not in s["speaches"]["environment"]
    assert "speaches-cache:/home/ubuntu/.cache/huggingface" in s["speaches"]["volumes"]
    models = s["speaches-models"]
    assert models["profiles"] == ["local"]
    assert models["restart"] == "no"
    assert "speaches" in models["depends_on"]
    script = models["command"][0]
    for model in (
        d.STT_MODEL,
        "speaches-ai/piper-en_US-amy-medium",
        "speaches-ai/piper-pl_PL-darkman-medium",
    ):
        assert model in script
    assert f"http://{d.SPEACHES_IP}:8000/v1/models/" in script


def test_whisper_runs_in_8_bits() -> None:
    """With 32-bit floats and a voice loaded, speaches does not fit its memory limit."""
    assert _services()["speaches"]["environment"]["WHISPER__COMPUTE_TYPE"] == "int8"


def test_llm_context_is_capped() -> None:
    cmd = [str(c) for c in _services()["llm"]["command"]]
    assert cmd[cmd.index("-c") + 1] == "8192"
    assert cmd[cmd.index("--parallel") + 1] == "1"
    assert "--jinja" in cmd
    assert "--chat-template-kwargs" in cmd
    assert '{"enable_thinking": false}' in cmd
    assert "${OTA_LOCAL_CHAT_HF:-unsloth/Qwen3.5-4B-GGUF:Q4_K_M}" in cmd
    assert "--no-mmproj" in cmd  # the picture part of the model needs 700 MB more
    assert cmd[cmd.index("--cache-ram") + 1] == "0"
    assert cmd[cmd.index("--ctx-checkpoints") + 1] == "3"
    assert cmd[cmd.index("--alias") + 1] == "${OTA_CHAT_MODEL:-" + d.CHAT_MODEL + "}"


def test_images_are_pinned_not_latest() -> None:
    for name, svc in _services().items():
        image = svc.get("image")
        if image is None:
            continue
        tag = image.split("@")[0].rsplit(":", 1)[-1] if ":" in image.split("/")[-1] else ""
        assert tag and not tag.startswith("latest"), name
        assert tag not in {"server", "server-cuda", "main"}, name
    assert "-cpu" in _services()["speaches"]["image"]


def _table_rows() -> dict[str, tuple[float, float]]:
    rows = {}
    for line in COMPOSE.read_text().splitlines():
        m = re.match(r"#\s*\|\s*([a-z-]+)\s*\|\s*([0-9.]+)\s*\|\s*(\d+)\s*\|", line)
        if m:
            rows[m.group(1)] = (float(m.group(2)), float(m.group(3)))
    return rows


def test_budget_table_matches_limits() -> None:
    rows = _table_rows()
    steady = {n: s for n, s in _hardened().items() if n not in ONE_SHOT | OPTIONAL}
    assert set(rows) == set(steady) | {"total"}
    for name, svc in steady.items():
        assert rows[name] == (_default(svc["cpus"]), _mem_mb(svc["mem_limit"])), name
    assert rows["total"][0] == pytest.approx(sum(r[0] for n, r in rows.items() if n != "total"))
    assert rows["total"][1] == sum(r[1] for n, r in rows.items() if n != "total")


def test_backup_service() -> None:
    svc = _services()["backup"]
    assert svc["profiles"] == ["backup"]
    assert "env_file" not in svc  # only the values it needs, not all of .env
    secrets = _env_keys(ROOT / ".env.setup.example") - {"OTA_DEVICE_ID"}
    assert not secrets & set(svc["environment"])
    # A directory that Docker makes belongs to root: the service could not write to it.
    assert svc["volumes"][0]["bind"] == {"create_host_path": False}
    assert f"adds {svc['cpus']} CPU and {_mem_mb(svc['mem_limit']):.0f} MB" in COMPOSE.read_text()
    # pg_dump must not be older than the server.
    image = _services()["postgres"]["image"]
    assert f"\nFROM {image}\n" in (ROOT / "backup" / "Dockerfile").read_text()
    assert "/backups/" in (ROOT / ".gitignore").read_text().splitlines()


def test_example_env_files_are_placeholders_and_ignored() -> None:
    ignored = (ROOT / ".gitignore").read_text().splitlines()
    for name in (".env", ".env.migrate", ".env.setup"):
        assert name in ignored
        assert (ROOT / f"{name}.example").exists()
    setup = (ROOT / ".env.setup.example").read_text()
    assert "replace-me" in setup and "POSTGRES_PASSWORD" in setup


def test_log_variables_reach_all_three_services() -> None:
    for name in ("server", "migrate", "db-setup"):
        env = _services()[name].get("environment", {})
        assert env.get("OTA_LOG_LEVEL") == "${OTA_LOG_LEVEL:-INFO}", name
        assert env.get("OTA_LOG_FORMAT") == "${OTA_LOG_FORMAT:-text}", name


def test_log_variables_are_documented() -> None:
    guides = ROOT / "docs" / "guides"
    for path in (ROOT / ".env.example", guides / "logging.md"):
        text = path.read_text(encoding="utf-8")
        for name in ("OTA_LOG_LEVEL", "OTA_LOG_FORMAT"):
            assert name in text, (path.name, name)
    assert "](logging.md)" in (guides / "user-guide.md").read_text(encoding="utf-8")


@pytest.mark.skipif(shutil.which("docker") is None, reason="docker not installed")
def test_compose_config_is_valid() -> None:
    result = subprocess.run(  # noqa: S603
        ["docker", "compose", "config", "-q"],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if "docker compose" in result.stderr and "not a docker command" in result.stderr:
        pytest.skip("docker compose plugin missing")
    assert result.returncode == 0, result.stderr
