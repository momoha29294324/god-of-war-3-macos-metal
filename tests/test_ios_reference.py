"""Compile upstream reference tests and exercise the iOS adapters directly."""
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "packaging/ios"
NX_TESTS = IOS / "third_party/nxnative/dm/gfx/tests"
PS4 = IOS / "third_party/ps4-native-mac"


@unittest.skipUnless(sys.platform == "darwin", "Apple clang and Blocks runtime required")
class IosReference(unittest.TestCase):
    def compile_and_run(self, compiler, sources, expected, *, flags=()):
        with tempfile.TemporaryDirectory(prefix="g3-reference-") as tmp:
            binary = Path(tmp) / "test"
            command = ["xcrun", "--sdk", "macosx", compiler, "-arch", "arm64", *flags,
                       "-I", IOS, *sources, "-o", binary]
            subprocess.run(command, check=True, timeout=60)
            result = subprocess.run([binary], text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(expected, result.stdout)

    @unittest.skipUnless(platform.machine() == "arm64", "native Apple Silicon required")
    def test_upstream_pacer(self):
        self.compile_and_run("clang", [NX_TESTS / "t_pace.c"], "16 checks, 0 failed",
                             flags=("-std=c11",))

    @unittest.skipUnless(platform.machine() == "arm64", "native Apple Silicon required")
    def test_upstream_hash_map(self):
        self.compile_and_run("clang", [NX_TESTS / "t_hmap.c"], "2 checks, 0 failed",
                             flags=("-std=c11",))

    @unittest.skipUnless(platform.machine() == "arm64", "native Apple Silicon required")
    def test_upstream_ib_chain(self):
        self.compile_and_run("clang++", [PS4 / "gnm_ib_chain_test.cc"], "gnm_ib_chain_test: PASS",
                             flags=("-std=c++17",))

    @unittest.skipUnless(platform.machine() == "arm64", "native Apple Silicon required")
    def test_ios_command_stream(self):
        self.compile_and_run("clang++", [ROOT / "tests/ios_reference_commandstream.cpp",
                                        IOS / "CommandStream.cpp"],
                             "PASS: iOS command stream", flags=("-std=c++17", "-Wall", "-Wextra", "-Werror"))

    @unittest.skipUnless(platform.machine() == "arm64", "native Apple Silicon required")
    def test_ios_physical_index(self):
        self.compile_and_run("clang", [ROOT / "tests/ios_reference_index.c"],
                             "PASS: iOS physical index", flags=("-std=c11", "-fblocks", "-Wall", "-Wextra", "-Werror"))


if __name__ == "__main__":
    unittest.main()
