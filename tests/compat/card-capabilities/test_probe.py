"""No browser: negative controls for exact capability and pixel gates."""

from copy import deepcopy
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory
from unittest import TestCase, main

from PIL import Image

HERE = Path(__file__).resolve().parent
FUN = run_path(str(HERE / "probe.py"))


class CapabilityGateTests(TestCase):
    def test_frozen_effect_reads_the_exact_name_fallback_not_desc_cn(self):
        card = {"title": {"text": "基线测试牌"}, "elixir": {"text": "1"}, "magic": {"text": "0"},
                "effect": {"text": "S0 fixture card"}}
        self.assertTrue(FUN["fixture_face_matches"](card))
        card["effect"]["text"] = "只用于回环 UI 测试"
        self.assertFalse(FUN["fixture_face_matches"](card))

    def test_signal_gate_fails_if_failure_cannot_be_triggered_independently(self):
        trace = {"queries": [{"args": ["container-type", "inline-size"], "native": True, "observed": True},
                             {"args": ["width", "1cqi"], "native": True, "observed": True}],
                 "flex": [{"host": [-10000, 0, 100, 20], "native": [-9955, 5, 10, 10],
                           "observed": [-9947, 5, 10, 10]}], "restored": True}
        failures = []
        FUN["verify_signal"](trace, False, True, failures)
        self.assertEqual(failures, [])
        FUN["verify_signal"](trace, True, True, failures)
        self.assertIn("did not isolate cqi", failures[0])
        trace["flex"][0]["observed"] = trace["flex"][0]["native"]
        FUN["verify_signal"](trace, False, True, failures)
        self.assertIn("requested flex condition", failures[1])

    def test_exact_pixel_and_dom_and_setup_failures_all_block(self):
        arm = {"failures": [], "scene": {"cards": [{"position": "absolute"}]}}
        with TemporaryDirectory(prefix="test-", dir=HERE) as tmp:
            directory = Path(tmp)
            image = Image.new("RGB", (3, 2), (30, 40, 50))
            image.save(directory / "A1.png")
            image.save(directory / "A2.png")
            compare = lambda data: FUN["compare"](directory, "A1", "A2", arm, data)
            self.assertTrue(compare(arm)["pass"])
            changed = deepcopy(arm)
            changed["scene"]["cards"][0]["position"] = "static"
            self.assertEqual(compare(changed)["differences"][0]["path"], "$/scene/cards/0/position")
            self.assertFalse(compare({**arm, "failures": ["missing real flex probe"]})["pass"])
            image.putpixel((2, 1), (30, 40, 51))
            image.save(directory / "A2.png")
            result = compare(arm)
            self.assertFalse(result["pass"])
            self.assertEqual(result["pixels"]["changedPixels"], 1)
            self.assertEqual(result["pixels"]["maxChannelDelta"], 1)


if __name__ == "__main__":
    main()
