"""The web flasher page and the firmware files it downloads (decision D8)."""

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from starlette.responses import FileResponse, PlainTextResponse, Response

from .page_data import render

router = APIRouter()
FIRMWARE_DIR = Path("/firmware")  # read-only volume filled by the firmware build service
FIRMWARE_FILES = {"manifest.json": "application/json", "merged.bin": "application/octet-stream"}


@router.get("/flasher", name="flasher")
def flasher(request: Request) -> Response:
    return render(request, "flasher.html", "Flasher")


@router.get("/firmware/{name}", name="firmware_file")
def firmware_file(name: str) -> Response:
    media_type = FIRMWARE_FILES.get(name)
    if media_type is None:
        raise HTTPException(status_code=404)
    for known, _type in FIRMWARE_FILES.items():
        if known == name:  # the path comes from the fixed list, never from the request
            path = FIRMWARE_DIR / known
            if path.is_file():
                return FileResponse(path, media_type=media_type)
    return PlainTextResponse("Firmware not built", status_code=404)
