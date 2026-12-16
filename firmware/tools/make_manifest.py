"""Write the esp-web-tools manifest.json for the merged firmware image.

Run: python3 make_manifest.py --build-dir build --out manifest.json --name N --version V
The offset of merged.bin is the lowest flash offset in flasher_args.json.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any


class ManifestError(Exception):
    """flasher_args.json is missing or unusable."""


def merged_offset(flasher_args: dict[str, Any]) -> int:
    files = flasher_args.get("flash_files")
    if not isinstance(files, dict) or not files:
        raise ManifestError("flasher_args.json has no 'flash_files' entries")
    try:
        return min(int(key, 0) for key in files)
    except ValueError as exc:
        raise ManifestError(f"flasher_args.json has a bad flash offset: {exc}") from exc


def build_manifest(flasher_args: dict[str, Any], name: str, version: str) -> dict[str, Any]:
    return {
        "name": name,
        "version": version,
        "new_install_prompt_erase": True,
        "builds": [
            {
                "chipFamily": "ESP32-C3",
                "parts": [{"path": "merged.bin", "offset": merged_offset(flasher_args)}],
            }
        ],
    }


def load_flasher_args(build_dir: Path) -> dict[str, Any]:
    path = build_dir / "flasher_args.json"
    if not path.is_file():
        raise ManifestError(f"flasher_args.json not found in {build_dir}")
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise ManifestError(f"flasher_args.json is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ManifestError("flasher_args.json is not a JSON object")
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-dir", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--name", required=True)
    parser.add_argument("--version", required=True)
    args = parser.parse_args(argv)
    try:
        manifest = build_manifest(load_flasher_args(args.build_dir), args.name, args.version)
    except ManifestError as exc:
        print(f"make_manifest: {exc}", file=sys.stderr)
        return 1
    args.out.write_text(json.dumps(manifest, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
