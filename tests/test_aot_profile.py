# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise cross-SDK guest profile use with synthetic translation units."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
import aot
import aot_profile
import mac_play_timing


class GuestProfile(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.src = self.root / "src"
        self.src.mkdir()
        for name in ("recomp.c", "recomp_00004.c", aot.SUBTITLE_UNIT, mac_play_timing.UNIT):
            (self.src / name).write_text("int test;\n")
        self.header = self.root / "Recompiler/include/src/test.h"
        self.header.parent.mkdir(parents=True)
        self.header.write_text("/* fixture */")
        stack.enter_context(patch.dict(os.environ, {"G3_AOT_HALF_PARTICLES": "0"}, clear=True))
        stack.enter_context(patch.object(aot, "tool", return_value="clang"))
        stack.enter_context(patch.object(aot.subprocess, "check_output", return_value=b"fixture clang\n"))
        stack.enter_context(patch.object(aot, "enable_default_subtitles", lambda text: text))
        stack.enter_context(patch.object(mac_play_timing, "bind_clock", lambda text: text + "// clock"))
        for module in ("play_cheats", "play_effects", "play_texture_trace"):
            stack.enter_context(patch(module + ".bind_sources", lambda files, dest: files))
        self.calls = []

        def run(args, check):
            self.assertTrue(check)
            if "merge" in args:
                Path(args[-1]).write_bytes(Path(args[-3]).read_bytes())
            else:
                self.calls.append(args)
                Path(args[-1]).write_bytes(b"object")

        stack.enter_context(patch.object(aot.subprocess, "run", run))
        self.profile = self.root / "guest.profdata"
        self.raw = self.root / "guest.profraw"

    def build(self, sdk="macosx", train=False):
        self.calls.clear()
        return aot.compile_units(self.src, self.root, self.root, sdk, 1, True,
                                 play_options=True, mac_clock=True, train_aot=train)

    def train(self):
        self.build(train=True)
        self.assertEqual(len(self.calls), 4)
        self.assertTrue(all("-fprofile-generate" in args for args in self.calls))
        self.assertEqual(sum("-do-counter-promotion=false" in args for args in self.calls), 1)
        inputs = json.loads((self.root / "macosx/aot-O3/aot-policy.json").read_bytes())["training"]
        self.assertNotEqual(inputs["units"][mac_play_timing.UNIT],
                            aot_profile.sha(self.src / mac_play_timing.UNIT))
        self.raw.write_bytes(b"counters")
        aot_profile.finish_training(self.root, inputs)
        os.environ["G3_AOT_PROFILE"] = str(self.profile)

    def test_reuse_and_profile_replacement(self):
        base = self.build()
        self.assertFalse(any("profile" in str(arg) for args in self.calls for arg in args if str(arg).startswith("-")))
        self.train()
        for sdk in ("macosx", "iphoneos"):
            paths = self.build(sdk)
            self.assertEqual(len(self.calls), 4)
            self.assertTrue(all("-fprofile-use=" + str(self.profile) in args for args in self.calls))
            self.assertFalse(set(paths) & set(base))
            self.build(sdk)
            self.assertFalse(self.calls)
        receipt = self.profile.with_suffix(".profdata.json")
        inputs = json.loads(receipt.read_bytes())["inputs"]
        self.profile.unlink()
        receipt.unlink()
        self.raw.write_bytes(b"new counters")
        aot_profile.finish_training(self.root, inputs)
        self.build()
        self.assertEqual(len(self.calls), 4)
        del os.environ["G3_AOT_PROFILE"]
        self.assertEqual(self.build(), base)
        self.assertFalse(self.calls)

    def test_reject_stale_inputs_and_counters_before_compiling(self):
        self.train()
        for path in (self.header, self.src / aot.SUBTITLE_UNIT, self.profile):
            original = path.read_bytes()
            path.write_bytes(original + b"X")
            with self.assertRaisesRegex(ValueError, "changed"):
                self.build("iphoneos")
            self.assertFalse(self.calls)
            path.write_bytes(original)
        self.profile.with_suffix(".profdata.json").unlink()
        with self.assertRaisesRegex(ValueError, "receipt"):
            self.build()
        self.assertFalse(self.calls)

    def test_training_requires_unique_output_and_mac_control(self):
        with self.assertRaisesRegex(ValueError, "Missing guest"):
            aot_profile.finish_training(self.root, {})
        with self.assertRaisesRegex(ValueError, "Mac replay"):
            self.build("iphoneos", train=True)
        self.train()
        with self.assertRaisesRegex(ValueError, "new guest"):
            aot_profile.finish_training(self.root, {})
        with self.assertRaisesRegex(ValueError, "unset"):
            self.build(train=True)
        os.environ["G3_AOT_PROFILE"] = "relative.profdata"
        with self.assertRaisesRegex(ValueError, "absolute"):
            self.build()
