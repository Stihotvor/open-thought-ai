"""ota-admin-hash: prompts twice, prints only the hash (admin login rule 1)."""

import pytest

from ota_server.web import admin_hash_cli
from ota_server.web.auth_password import PasswordChecker

PW = "test-password-cli-one"


def feed(monkeypatch: pytest.MonkeyPatch, answers: list[str]) -> list[str]:
    prompts: list[str] = []
    it = iter(answers)

    def fake_getpass(prompt: str = "") -> str:
        prompts.append(prompt)
        return next(it)

    monkeypatch.setattr("getpass.getpass", fake_getpass)
    return prompts


def test_prints_only_the_hash(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """QA-147 (hash printed and verifies; the hidden prompt itself is manual)."""
    prompts = feed(monkeypatch, [PW, PW])
    assert admin_hash_cli.main([]) == 0
    out = capsys.readouterr()
    assert len(prompts) == 2
    line = out.out.strip()
    assert line.startswith("$argon2id$") and "\n" not in line
    assert PasswordChecker(line).verify(PW) is True
    assert PW not in out.out + out.err


def test_mismatch_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    feed(monkeypatch, [PW, PW + "x"])
    with pytest.raises(SystemExit) as exc:
        admin_hash_cli.main([])
    assert exc.value.code == 1
    out = capsys.readouterr()
    assert out.out == ""
    assert "match" in out.err
    assert PW not in out.err


def test_empty_password_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    feed(monkeypatch, ["", ""])
    with pytest.raises(SystemExit) as exc:
        admin_hash_cli.main([])
    assert exc.value.code == 1
    assert capsys.readouterr().out == ""


def test_no_password_argument(capsys: pytest.CaptureFixture[str]) -> None:
    """QA-148: a password in argv is refused and no hash printed."""
    with pytest.raises(SystemExit) as exc:
        admin_hash_cli.main([PW])
    assert exc.value.code != 0
    assert PW not in capsys.readouterr().out
