"""Tests for gen_sounds.py. Run: python3 firmware/tools/test_gen_sounds.py"""

import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_sounds  # noqa: E402

SOUNDS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "main", "sounds")


def read_dir(path: str) -> dict[str, bytes]:
    out = {}
    for name in sorted(os.listdir(path)):
        with open(os.path.join(path, name), "rb") as f:
            out[name] = f.read()
    return out


class GenSoundsTest(unittest.TestCase):
    def test_generator_is_repeatable(self) -> None:
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            self.assertEqual(gen_sounds.main([a]), 0)
            self.assertEqual(gen_sounds.main([b]), 0)
            first = read_dir(a)
            self.assertEqual(len(first), 10)
            self.assertEqual(first, read_dir(b))
            if os.path.isdir(SOUNDS):
                self.assertEqual(first, read_dir(SOUNDS))

    def test_clip_too_long_exits_nonzero_and_writes_nothing(self) -> None:
        with self.assertRaises(ValueError):
            gen_sounds.check_clip([0] * 8001)
        gen_sounds.check_clip([0] * 8000)
        with tempfile.TemporaryDirectory() as d:
            long_clips = {"unknown.pcm": [0] * 8001, "internal.pcm": [0] * 10}
            with mock.patch.object(gen_sounds, "build_all", return_value=long_clips):
                self.assertNotEqual(gen_sounds.main([d]), 0)
            self.assertEqual(os.listdir(d), [])

    def test_clips_are_in_range_and_even(self) -> None:
        for name, samples in gen_sounds.build_all().items():
            self.assertLessEqual(max(abs(s) for s in samples), 12000, name)
            self.assertEqual(len(gen_sounds.to_bytes(samples)) % 2, 0)


if __name__ == "__main__":
    unittest.main()
