#!/usr/bin/env python3
"""Generate the error earcons as raw PCM (16 kHz, mono, s16le).

Usage: python3 firmware/tools/gen_sounds.py [out_dir]
Deterministic: no random source, no timestamp. Standard library only.
"""
import math
import os
import struct
import sys
from typing import Dict, List, Optional, Sequence, Tuple

RATE = 16000
PEAK = 12000
FADE_MS = 10
MAX_SAMPLES = 8000  # 0.5 s

# A note is (start_hz, end_hz, ms, tremolo_hz); a gap is (0, 0, ms, 0).
Note = Tuple[float, float, int, float]


def n(hz: float, ms: int) -> Note:
    return (hz, hz, ms, 0.0)


def gap(ms: int) -> Note:
    return (0, 0, ms, 0.0)


CLIPS: Dict[str, List[Note]] = {
    "no_speech": [n(660, 120), gap(60), n(660, 120)],
    "stt_failed": [n(880, 100), n(660, 100), n(440, 150)],
    "llm_failed": [n(523, 100), n(392, 100), n(262, 200)],
    "rate_limited": [
        x for i in range(4) for x in ([gap(40)] if i else []) + [n(440, 80)]
    ],
    "tts_failed": [n(784, 100), n(587, 100), n(392, 150), gap(50), n(392, 80)],
    "too_many_turns": [n(330, 80), gap(40), n(330, 80), gap(40), n(330, 80)],
    "tool_timeout": [(400, 800, 250, 0.0), gap(50), n(400, 100)],
    "confirm_timeout": [n(587, 150), n(440, 250)],
    "internal": [(220, 220, 400, 8.0)],
    "unknown": [n(330, 200)],
}


def render_note(note: Note) -> List[int]:
    f0, f1, ms, trem = note
    count = RATE * ms // 1000
    if f0 == 0:
        return [0] * count
    fade = RATE * FADE_MS // 1000
    out: List[int] = []
    phase = 0.0
    for i in range(count):
        freq = f0 + (f1 - f0) * i / count
        phase += 2 * math.pi * freq / RATE
        amp = 1.0
        if trem:
            amp = 0.5 + 0.5 * math.cos(2 * math.pi * trem * i / RATE)
        env = min(1.0, (i + 1) / fade, (count - i) / fade)
        out.append(int(round(PEAK * amp * env * math.sin(phase))))
    return out


def render(notes: Sequence[Note]) -> List[int]:
    samples: List[int] = []
    for note in notes:
        samples.extend(render_note(note))
    return samples


def check_clip(samples: Sequence[int]) -> None:
    if len(samples) > MAX_SAMPLES:
        raise ValueError(f"clip has {len(samples)} samples, max {MAX_SAMPLES}")
    if len(to_bytes(samples)) % 2:
        raise ValueError("odd byte count")


def to_bytes(samples: Sequence[int]) -> bytes:
    return struct.pack("<%dh" % len(samples), *samples)


def build_all() -> Dict[str, List[int]]:
    return {name + ".pcm": render(notes) for name, notes in CLIPS.items()}


def main(argv: Optional[List[str]] = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    here = os.path.dirname(os.path.abspath(__file__))
    out_dir = args[0] if args else os.path.join(here, "..", "main", "sounds")
    clips = build_all()
    try:
        for name, samples in clips.items():
            check_clip(samples)
    except ValueError as e:
        print(f"gen_sounds: {e}", file=sys.stderr)
        return 1
    os.makedirs(out_dir, exist_ok=True)
    for name, samples in clips.items():
        with open(os.path.join(out_dir, name), "wb") as f:
            f.write(to_bytes(samples))
    return 0


if __name__ == "__main__":
    sys.exit(main())
