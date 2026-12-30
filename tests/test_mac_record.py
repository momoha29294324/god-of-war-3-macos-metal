"""Compare synchronous and deferred replay on real Metal 4 queues.

Both shaders and all input data are synthetic. The library and executable are
built in a temporary directory; no game or other graphics backend is involved.
"""
from pathlib import Path
import os
import platform
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "packaging/ios"
SHADER = r"""
#include <metal_stdlib>
using namespace metal;

struct RecordVertex {
    float4 position [[position]];
    uint value [[flat]];
};

vertex RecordVertex record_vertex(uint vertexID [[vertex_id]],
    device const uint *v0 [[buffer(0)]], device const uint *v3 [[buffer(3)]]) {
    const float2 p[] = {float2(-1,-1), float2(3,-1), float2(-1,3)};
    return {float4(p[vertexID],0,1), v0[0] ^ v3[0]};
}

vertex RecordVertex read_attachment(uint vertexID [[vertex_id]],
    device const uint *v0 [[buffer(0)]], device const uint *expected [[buffer(1)]],
    texture2d<uint, access::read> prior [[texture(0)]]) {
    const float2 p[] = {float2(-1,-1), float2(3,-1), float2(-1,3)};
    // Slot zero's low byte is the one-based pixel number in both fixtures.
    uint4 pixel=prior.read(uint2((v0[0] & 255u)-1u,0));
    return {float4(p[vertexID],0,1), pixel.y==expected[0] ? pixel.x : 0u};
}

fragment uint4 record_fragment(RecordVertex in [[stage_in]],
    device const uint *f0 [[buffer(0)]], device const uint *f3 [[buffer(3)]],
    device const uint *f25 [[buffer(25)]]) {
    return uint4(in.value, f0[0], f3[0], f25[0]);
}

kernel void record_compute(texture2d<uint, access::read> src [[texture(0)]],
    device const uint *input [[buffer(0)]], device uint4 *output [[buffer(1)]]) {
    uint i=input[0];
    output[0]=src.read(uint2(i%64u,0)) ^ uint4(i,i*3u,~i,0x5a5a5a5au);
}
"""


@unittest.skipUnless(sys.platform == "darwin" and platform.machine() == "arm64",
                     "native Apple Silicon Metal 4 is required")
class MacRecord(unittest.TestCase):
    def test_recording_matches_synchronous_gpu(self):
        with tempfile.TemporaryDirectory(prefix="g3-record-") as folder:
            tmp = Path(folder)
            source, air = tmp / "record.metal", tmp / "record.air"
            library, binary = tmp / "record.metallib", tmp / "record-test"
            source.write_text(SHADER + "\n" + (IOS / "DepthOnly.metal").read_text())
            subprocess.run([
                "xcrun", "--sdk", "macosx", "metal", "-target", "air64-apple-macos26.0",
                "-std=metal4.0", "-c", source, "-o", air,
            ], cwd=ROOT, check=True, timeout=60)
            subprocess.run([
                "xcrun", "--sdk", "macosx", "metallib", air, "-o", library,
            ], cwd=ROOT, check=True, timeout=60)
            subprocess.run([
                "xcrun", "--sdk", "macosx", "clang", "-arch", "arm64",
                "-mmacosx-version-min=26.0", "-fobjc-arc", "-fblocks",
                "-Wall", "-Wextra", "-Werror", "-DG3_RECORD_TEST", "-DGOW3_IOS_PLAY=1", "-I", IOS,
                ROOT / "tests/mac_record.m", IOS / "MetalReplay.m", IOS / "Timeline.m",
                "-framework", "Foundation", "-framework", "Metal", "-o", binary,
            ], cwd=ROOT, check=True, timeout=60)

            snapshots = []
            for mode, merge, policy in (("0", "0", "small"), ("0", "1", "small"),
                                        ("1", "0", "small"), ("1", "1", "small"),
                                        ("1", "0", "default"), ("1", "0", "bounded")):
                output = tmp / f"output-{mode}-{merge}-{policy}.bin"
                env = os.environ.copy()
                env["G3_OPTIMIZE_MATERIALS"] = mode
                env["G3_METAL_STATS"] = "1"
                env["G3_PACK_BINDINGS"] = "0" if policy == "bounded" else "1"
                env["G3_QUEUE_QUERIES"] = "0" if policy == "bounded" else "1"
                env["DM_NVN_ENC_THREAD"] = mode
                env["DM_NVN_SUB_MERGE"] = merge
                for key in ("DM_NVN_CUT", "DM_NVN_CUT_BUSY", "DM_NVN_PASS_SPLIT", "DM_NVN_PASS_SPLIT_MAX"):
                    env.pop(key, None)
                if policy == "small":
                    env["DM_NVN_CUT"] = "16"
                if policy != "default":
                    env["DM_NVN_CUT_BUSY"] = "1"
                # This test measures results, not the optional GPU diagnostics.
                env.pop("DM_NVN_GPUPROF", None)
                result = subprocess.run([binary, library, output, mode, merge], cwd=ROOT,
                                        env=env, text=True, capture_output=True, timeout=45)
                if result.returncode == 77:
                    self.skipTest(result.stderr.strip() or "Metal 4 device unavailable")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(f"PASS: Metal 4 record mode={mode} merge={merge}", result.stdout)
                self.assertRegex(result.stdout, r"Metal 4 GPU spans at 60 samples=[1-9]\d* invalid=0 overflow=0 "
                                                r"covered_ms=[\d.]+ gap_ms=[\d.]+ max_gap_ms=[\d.]+ "
                                                r"after_query_ms=[\d.]+ producer_ms=[\d.]+ recorder_ms=[\d.]+ "
                                                r"precommit_ms=[\d.]+ queued_ms=[\d.]+ unknown_ms=0\.000 "
                                                r"after_present_ms=[\d.]+")
                self.assertRegex(result.stdout, r"Metal 4 producer at 60 before_submit_ms=0\.000 boundary_ms=0\.000 "
                                                r"snapshot_ms=0\.000 dispatch_ms=0\.000 pm4_ms=0\.000 "
                                                r"flip_wait_ms=0\.000 untracked_ms=[\d.]+ pacing_overlap_ms=0\.000 "
                                                r"after_present_overlap_ms=[\d.]+ prior_flip_overlap_ms=0\.000")
                if mode == "1":
                    saved = "0[.]0" if policy == "bounded" else "[1-9][0-9]*[.][0-9]"
                    self.assertRegex(result.stdout, rf"Metal 4 handoff at 60: .* {saved} records saved")
                self.assertTrue(output.is_file(), result.stdout + result.stderr)
                snapshots.append(output.read_bytes())
                print(result.stdout, end="")
                if result.stderr:
                    print(result.stderr, end="", file=sys.stderr)
            self.assertGreater(len(snapshots[0]), 1_000_000)
            for actual in snapshots[1:]:
                self.assertEqual(snapshots[0], actual,
                                 "synchronous, recorded, or merged GPU bytes differ")


if __name__ == "__main__":
    unittest.main()
