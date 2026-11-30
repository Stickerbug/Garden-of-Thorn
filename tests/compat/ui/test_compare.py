"""Negative and positive tests for the exact screenshot/structure comparators."""

import tempfile
import unittest
from pathlib import Path

from PIL import Image

from probe import HERE, changes, pixel_diff


class CompareTests(unittest.TestCase):
    def test_detects_single_pixel_and_writes_local_overlay(self):
        with tempfile.TemporaryDirectory(prefix="pixel-test-", dir=HERE) as tmp:
            old, new, diff = (Path(tmp) / f"{part}.png" for part in ("old", "new", "diff"))
            image = Image.new("RGB", (6, 5), (21, 25, 25))
            image.save(old)
            image.save(new)
            self.assertTrue(pixel_diff(old, new, diff)["equal"])
            self.assertFalse(diff.exists())
            image.putpixel((3, 2), (22, 25, 25))
            image.save(new)
            found = pixel_diff(old, new, diff)
            self.assertFalse(found["equal"])
            self.assertEqual((found["changedPixels"], found["maxChannelDelta"], found["bbox"]), (1, 1, (3, 2, 4, 3)))
            self.assertTrue(diff.is_file())

    def test_reports_structural_location(self):
        old = {"interaction": {"focus": [{"id": "btn-connect"}]}}
        new = {"interaction": {"focus": [{"id": "btn-other"}]}}
        self.assertEqual(changes(old, old), [])
        self.assertEqual(changes(old, new), [
            {"path": "$/interaction/focus/0/id", "old": "btn-connect", "candidate": "btn-other"},
        ])


if __name__ == "__main__":
    unittest.main()
