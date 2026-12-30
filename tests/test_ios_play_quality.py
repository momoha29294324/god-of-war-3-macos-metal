# SPDX-License-Identifier: GPL-2.0-or-later
import hashlib
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

IOS = pathlib.Path(__file__).resolve().parents[1] / "packaging/ios"
sys.path.insert(0, str(IOS))
import play_effects


class PlayQuality(unittest.TestCase):
    def test_shake_bound_only_after_qualified_transform(self):
        loads = "\n".join(f"rc_vset(&vr[{reg}], rc_vld((0x{offset}ull + r[0]), 16), 16, 1);"
                          for reg, offset in ((0, "90"), (1, "a0"), (2, "b0"), (9, "c0")))
        body = "void f_3f490(BbCpu *c) {\nupdate();\n" + loads + "\ncompose();\n}"
        with patch.object(play_effects, "CAMERA_SHA256", hashlib.sha256(body.encode()).hexdigest()):
            bound = play_effects.bind_camera_shake(body)
            self.assertIn(loads + "\ng3ScaleCameraShake(vr[0].f, vr[1].f, vr[2].f, vr[9].f, "
                          "g3ActiveQuality.cameraShakePercent);\ncompose();", bound)
            for invalid in ("", body + body, body.replace("update()", "changed()"), bound):
                with self.assertRaises(ValueError):
                    play_effects.bind_camera_shake(invalid)

    def test_exposure_resets_only_vertex_formats_before_binding(self):
        position = "r[6] = (uint32_t)(0x0ull);\nr[2] = (uint32_t)(0x14ull);"
        body = "void f_1642d0(BbCpu *c) {\nuint64_t *r = c->r;\n" + position + "\nbind(r);\n}"
        with patch.object(play_effects, "EXPOSURE_SHA256", hashlib.sha256(body.encode()).hexdigest()):
            for invalid in ("", body + body, body.replace("bind(r)", "changed(r)")):
                with self.assertRaises(ValueError):
                    play_effects.bind_exposure(invalid)
            bound = play_effects.bind_exposure(body)
        fixture = r"""
#include <assert.h>
#include <stdint.h>
typedef struct { uint64_t r[8]; } BbCpu;
static uint32_t attrs[16][4];
#define rc_ld(a,n) (*(uint32_t *)(a))
#define rc_st(a,n,v) (*(uint32_t *)(a) = (v))
static void bind(uint64_t *r) {
    assert(r[6] == 0 && r[2] == 20);
    for (unsigned i = 0; i < 16; i++) {
        assert(attrs[i][3] == 0xfff87fffu);
        assert(attrs[i][0] == i && !attrs[i][1] && !attrs[i][2]);
    }
}
@producer@
int main(void) {
    BbCpu c = {0};
    c.r[7] = (uintptr_t)attrs - 0x428;
    for (unsigned i = 0; i < 16; i++) {
        attrs[i][0] = i;
        attrs[i][3] = UINT32_MAX;
    }
    f_1642d0(&c);
    f_1642d0(&c);
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            binary = pathlib.Path(tmp) / "exposure"
            subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", "-x", "c", "-", "-o", binary],
                           input=fixture.replace("@producer@", bound), text=True, check=True)
            subprocess.run([binary], check=True)

    @unittest.skipUnless(sys.platform == "darwin", "requires Apple Foundation")
    def test_preferences_focus_and_msaa(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = pathlib.Path(tmp) / "quality"
            subprocess.run(["xcrun", "clang", "-fobjc-arc", "-Wall", "-Werror", "-I", IOS,
                            pathlib.Path(__file__).with_name("ios_play_quality.m"),
                            "-framework", "Foundation", "-o", binary], check=True)
            subprocess.run([binary], check=True)

    def test_qualified_effect_gates(self):
        body = "void f_11(BbCpu *c) {\nif (rc_cond(c)) goto L_22;\nwork();\nL_22: done();\n}"
        digest = hashlib.sha256(body.encode()).hexdigest()

        def bind(source, effect):
            return play_effects.bind_gate(source, "11", digest, effect, "22")

        bloom = bind(body, "G3Bloom")
        self.assertEqual(bloom.count("!rc_ld("), 3)
        self.assertIn("goto L_22;\nif (rc_cond(c))", bloom)
        self.assertIn("L_22: if (!g3ActiveQuality.enabled[G3SoftParticles]) r[0] &= ~0xffull;",
                      bind(body, "G3SoftParticles"))
        for damaged in ("", body + body, body.replace("work()", "changed()")):
            with self.assertRaises(ValueError):
                bind(damaged, "G3Shadows")
        with self.assertRaises(ValueError):
            play_effects.bind_sources([], None)
