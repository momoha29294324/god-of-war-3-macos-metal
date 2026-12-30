"""Verify linked iPhoneOS Metal exports and AIR resource reflection offline."""
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
from metal_exports import exports, inspect_library


SOURCE = r'''
#include <metal_stdlib>
using namespace metal;
[[clang::noinline]] float not_exported_only(float value) { return value * value; }
vertex float4 apple_test_vertex(uint id [[vertex_id]]) { return float4(float(id), 0, 0, 1); }
[[early_fragment_tests]] fragment float4 apple_test_fragment(
    texture2d<float> tex [[texture(0)]],
    texture2d_array<float> layered [[texture(1)]],
    texture3d<float> volume [[texture(3)]],
    array<texture2d<float>, 2> many [[texture(5)]],
    sampler samp [[sampler(2)]], constant float &gain [[buffer(4)]]) {
    return (tex.sample(samp, float2(0.5)) + layered.sample(samp, float2(0.5), 0)
        + volume.sample(samp, float3(0.5)) + many[0].sample(samp, float2(0.5))
        + many[1].sample(samp, float2(0.5))) * not_exported_only(gain);
}
kernel void apple_test_compute(device uint *out [[buffer(0)]],
                               uint id [[thread_position_in_grid]]) { out[id] = id + 1; }
'''

INDIRECT_SOURCE = r'''
#include <metal_stdlib>
using namespace metal;
struct Resources { texture2d<float> tex [[id(3)]]; sampler samp [[id(4)]]; };
[[host_name("renamed_export")]] fragment float4 original_name(
    constant Resources &arg [[buffer(5)]]) {
    return arg.tex.sample(arg.samp, float2(0.5));
}
'''


class AppleMetalExports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("xcrun"):
            raise unittest.SkipTest("Apple offline Metal toolchain is unavailable")
        cls.tmp = tempfile.TemporaryDirectory(prefix="metal-exports-")
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name)
        (cls.root / "main.metal").write_text(SOURCE)
        (cls.root / "indirect.metal").write_text(INDIRECT_SOURCE)
        cls.ios = cls.compile("iphoneos", "air64-apple-ios26.0", "main")
        cls.mac = cls.compile("macosx", "air64-apple-macos26.0", "main")
        cls.sim = cls.compile("iphonesimulator", "air64-apple-ios26.0-simulator", "main")
        cls.indirect = cls.compile("iphoneos", "air64-apple-ios26.0", "indirect")

    @classmethod
    def compile(cls, sdk, triple, source):
        output = cls.root / (sdk + "-" + source)
        air, lib = output.with_suffix(".air"), output.with_suffix(".metallib")
        subprocess.run(["xcrun", "--sdk", sdk, "metal", "-target", triple,
                        "-std=metal4.0", "-c", str(cls.root / (source + ".metal")),
                        "-o", str(air)], check=True, capture_output=True)
        subprocess.run(["xcrun", "--sdk", sdk, "metallib", str(air), "-o", str(lib)],
                       check=True, capture_output=True)
        return lib

    def test_actual_export_table_and_entry_stages(self):
        blob = self.ios.read_bytes()
        expected = {"apple_test_vertex": "vertex", "apple_test_fragment": "fragment",
                    "apple_test_compute": "compute"}
        self.assertEqual(exports(blob), expected)
        # This name really exists in AIR, but it is an internal helper, not an export.
        self.assertIn(b"not_exported_only", blob)
        self.assertNotIn("not_exported_only", exports(blob))
        names = subprocess.run(["xcrun", "metal-nm", "--just-symbol-name", str(self.ios)],
                               check=True, capture_output=True, text=True).stdout.splitlines()
        self.assertEqual(set(names), set(expected))

    def test_reflects_final_shapes_and_binding_slots(self):
        result = inspect_library(self.ios.read_bytes())
        self.assertEqual(result["apple_test_vertex"],
                         {"stage": "vertex", "textures": {}, "buffers": [], "samplers": []})
        self.assertEqual(result["apple_test_compute"],
                         {"stage": "compute", "textures": {}, "buffers": [0], "samplers": [], "buffer_names": {0: "out"}})
        self.assertEqual(result["apple_test_fragment"], {
            "stage": "fragment", "textures": {0: "texture2d", 1: "texture2d_array",
                                             3: "texture3d", 5: "texture2d", 6: "texture2d"},
            "buffers": [4], "samplers": [2], "buffer_names": {4: "gain"},
        })
        with_access = inspect_library(self.ios.read_bytes(), with_access=True)
        self.assertIn(with_access["apple_test_compute"]["access"]["buffer"][0], ("write", "read_write"))
        self.assertEqual(with_access["apple_test_fragment"]["access"]["texture"][0], "sample")

    def test_wrong_platform_and_spoofed_header_are_rejected(self):
        ios = self.ios.read_bytes()
        for file in (self.mac, self.sim):
            wrong = file.read_bytes()
            with self.subTest(platform=file.name), self.assertRaises(ValueError):
                inspect_library(wrong)
            # Even a forged iPhoneOS header cannot turn macOS/simulator AIR into iOS.
            spoofed = ios[:12] + wrong[12:]
            with self.subTest(platform=file.name, spoofed=True), self.assertRaises(ValueError):
                exports(spoofed)

    def test_indirect_arguments_fail_closed_for_binding_inspection(self):
        blob = self.indirect.read_bytes()
        self.assertEqual(exports(blob), {"renamed_export": "fragment"})
        with self.assertRaisesRegex(ValueError, "indirect_buffer"):
            inspect_library(blob)

    def test_malformed_containers_fail_closed(self):
        blob = self.ios.read_bytes()
        for damaged in (b"", b"MTLB", blob[:87], blob[:-1], blob + b"garbage"):
            with self.subTest(length=len(damaged)), self.assertRaises(ValueError):
                exports(damaged)
        bad_count = bytearray(blob)
        struct.pack_into("<I", bad_count, 88, 0xffffffff)
        with self.assertRaises(ValueError):
            exports(bytes(bad_count))
        bad_hash = bytearray(blob)
        bad_hash[-1] ^= 1
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            exports(bytes(bad_hash))
        bad_tag = bytearray(blob)
        tag = bad_tag.find(b"VERS", 92)
        self.assertGreater(tag, 0)
        bad_tag[tag:tag + 4] = b"NOPE"
        with self.assertRaises(ValueError):
            exports(bytes(bad_tag))
        bad_metadata = bytearray(blob)
        public = struct.unpack_from("<Q", blob, 40)[0]
        self.assertEqual(bad_metadata[public + 4:public + 8], b"ENDT")
        bad_metadata[public + 4:public + 8] = b"NOPE"
        with self.assertRaises(ValueError):
            exports(bytes(bad_metadata))

    def test_table_name_and_stage_must_match_real_air_entry(self):
        blob = self.ios.read_bytes()
        wrong_name = blob.replace(b"apple_test_vertex\0", b"apple_fake_vertex\0", 1)
        self.assertEqual(len(wrong_name), len(blob))
        self.assertNotEqual(wrong_name, blob)
        with self.assertRaisesRegex(ValueError, "name disagrees"):
            exports(wrong_name)
        wrong_stage = bytearray(blob)
        tag = wrong_stage.find(b"TYPE\x01\x00", 92)
        self.assertGreater(tag, 0)
        self.assertIn(wrong_stage[tag + 6], (0, 1, 2))
        wrong_stage[tag + 6] = (wrong_stage[tag + 6] + 1) % 3
        with self.assertRaisesRegex(ValueError, "stage disagrees"):
            exports(bytes(wrong_stage))


if __name__ == "__main__":
    unittest.main()
