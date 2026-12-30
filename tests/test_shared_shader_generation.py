"""Exercise both production generators with one synthetic vertex and real offline SDKs."""
import json
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
import shaders
import supplement
from test_mac_vertex_fetch import fixture
from vertex_fetch import vertex_fetch

ASSEMBLY = """OpCapability Shader
OpMemoryModel Logical GLSL450
OpEntryPoint Vertex %main "main" %position
OpDecorate %position BuiltIn Position
%void = OpTypeVoid
%fn = OpTypeFunction %void
%float = OpTypeFloat 32
%v4 = OpTypeVector %float 4
%ptr = OpTypePointer Output %v4
%position = OpVariable %ptr Output
%zero = OpConstant %float 0
%one = OpConstant %float 1
%p = OpConstantComposite %v4 %zero %zero %zero %one
%main = OpFunction %void None %fn
%label = OpLabel
OpStore %position %p
OpReturn
OpFunctionEnd
"""


@unittest.skipUnless(sys.platform == "darwin" and all(shutil.which(x) for x in (
    "xcrun", "spirv-as", "spirv-cross")), "requires Xcode and SPIR-V CLI tools")
class SharedShaderGeneration(unittest.TestCase):
    def test_real_base_and_supplement_for_both_sdks(self):
        with tempfile.TemporaryDirectory(prefix="g3-shader-entry-") as temp:
            root = Path(temp)
            cache = root / "cache"
            cache.mkdir()
            work = root / "work"
            meta, shader, layout = fixture([(0, 0, (4, 5, 6, 7))])
            name = f"g3_{shader:016x}_0"
            spv = cache / f"0x{shader:016x}_0.spv"
            subprocess.run(["spirv-as", "--target-env", "spv1.0", "-o", spv, "-"],
                           input=ASSEMBLY.encode(), check=True)
            mkey = shader ^ ((0x9e3779b9 + (shader << 12) + (shader >> 4)) & 0xffffffffffffffff)
            metadata = cache / f"0x{mkey:016x}.meta"
            metadata.write_bytes(meta)
            target_keys = []
            generated = []
            for sdk in ("macosx", "iphoneos"):
                shaders.compile_library(cache, work, 1, sdk)
                base = (work if sdk == "iphoneos" else work / sdk) / "shaders"
                manifest = json.loads((base/"guest.json").read_text())
                self.assertEqual(manifest["target"], sdk)
                self.assertEqual(manifest["programs"][0]["function"], name)
                binding = manifest["programs"][0]["bindings"]
                self.assertEqual(bytes.fromhex(binding["layout"]), layout)
                self.assertEqual(bytes.fromhex(binding["fetch"]), vertex_fetch(meta, shader, layout))
                data = supplement.compile_extra(work, sdk, 1, cache)
                payload = plistlib.loads(data.read_bytes())
                self.assertEqual(payload["fetches"][name], vertex_fetch(meta, shader, layout))
                self.assertEqual(payload["layouts"][name], layout)
                self.assertTrue((data.parent/("clip_"+name+".air")).is_file())
                generated.append((data.parent/(name+".metal")).read_bytes())
                stamp = data.parent/"native.key"
                target_keys.append(json.loads(stamp.read_text())["key"])
                self.assertIn(b"g3_view [[buffer(28)]]", (data.parent/("clip_"+name+".metal")).read_bytes())
                t0 = data.stat().st_mtime_ns
                supplement.compile_extra(work, sdk, 1, cache)
                self.assertEqual(data.stat().st_mtime_ns, t0, "warm link must be reusable")
                air = data.parent/(name+".air")
                air.write_bytes(b"bad output")
                supplement.compile_extra(work, sdk, 1, cache)
                self.assertNotEqual(air.read_bytes(), b"bad output")
            self.assertEqual(*generated)
            self.assertNotEqual(*target_keys)
            # Change actual layout-derived bytes with unmodified SPIR-V and prove invalidation.
            updated, _, _ = fixture([(0, 0, (7, 6, 5, 4))])
            metadata.write_bytes(updated)
            data = supplement.compile_extra(work, "iphoneos", 1, cache)
            self.assertNotEqual(json.loads((data.parent/"native.key").read_text())["key"], target_keys[1])
            self.assertNotEqual(plistlib.loads(data.read_bytes())["fetches"][name],
                                vertex_fetch(meta, shader, layout))


if __name__ == "__main__":
    unittest.main()
