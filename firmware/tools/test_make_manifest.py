"""Tests for make_manifest.py. Run: pytest firmware/tools/test_make_manifest.py -q"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_manifest  # noqa: E402

SAMPLE = {
    "flash_files": {
        "0x0": "bootloader/bootloader.bin",
        "0x8000": "partition_table/partition-table.bin",
        "0x10000": "open_thought_ai.bin",
    }
}


def _run(tmp_path: Path, args: dict | str | None) -> tuple[int, Path]:
    build = tmp_path / "build"
    build.mkdir()
    if isinstance(args, dict):
        (build / "flasher_args.json").write_text(json.dumps(args))
    elif isinstance(args, str):
        (build / "flasher_args.json").write_text(args)
    out = tmp_path / "manifest.json"
    code = make_manifest.main(
        [
            "--build-dir",
            str(build),
            "--out",
            str(out),
            "--name",
            "open-thought-ai",
            "--version",
            "0.1.0",
        ]
    )
    return code, out


def test_manifest_has_required_fields() -> None:
    m = make_manifest.build_manifest(SAMPLE, "open-thought-ai", "0.1.0")
    assert m["name"] == "open-thought-ai"
    assert m["version"] == "0.1.0"
    assert m["new_install_prompt_erase"] is True
    assert len(m["builds"]) == 1
    assert m["builds"][0]["chipFamily"] == "ESP32-C3"


def test_one_part_at_offset_zero() -> None:
    m = make_manifest.build_manifest(SAMPLE, "n", "1")
    assert m["builds"][0]["parts"] == [{"path": "merged.bin", "offset": 0}]


def test_offset_read_from_flasher_args() -> None:
    args = {"flash_files": {"0x1000": "boot.bin", "0x10000": "app.bin"}}
    m = make_manifest.build_manifest(args, "n", "1")
    assert m["builds"][0]["parts"][0]["offset"] == 0x1000


def test_missing_flasher_args_exits_1(tmp_path: Path, capsys) -> None:
    code, out = _run(tmp_path, None)
    assert code == 1
    assert not out.exists()
    assert "flasher_args.json" in capsys.readouterr().err


def test_invalid_flasher_args_exits_1(tmp_path: Path, capsys) -> None:
    code, out = _run(tmp_path, "{not json")
    assert code == 1 and not out.exists()
    assert "not valid JSON" in capsys.readouterr().err
    (tmp_path / "x").mkdir()
    code, out = _run(tmp_path / "x", {"other": 1})
    assert code == 1 and not out.exists()
    assert "flash_files" in capsys.readouterr().err


def test_written_file_is_valid_json(tmp_path: Path) -> None:
    code, out = _run(tmp_path, SAMPLE)
    assert code == 0
    assert json.loads(out.read_text())["builds"][0]["parts"][0]["offset"] == 0
