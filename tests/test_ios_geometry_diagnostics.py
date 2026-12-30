# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the iOS fatal geometry classification without a GPU or guest input."""
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == "darwin" and platform.machine() == "arm64", "Apple Silicon Foundation fixture")
class GeometryDiagnostics(unittest.TestCase):
    def test_missing_program_recipe_and_safe_read_failures(self):
        geometry = (ROOT / "packaging/ios/Geometry.inc").read_text()
        layout = geometry[geometry.index("static uintptr_t g3Address"):
                          geometry.index("static MTLVertexFormat g3VertexFormat")]
        classifier = geometry[geometry.index("static const char *g3GeometryShaderReason"):
                              geometry.index("- (void)g3LogGeometryShader")]
        fixture = r"""
#import <Foundation/Foundation.h>
#include "PerfPhases.h"
#include <assert.h>
#include <string.h>
#undef TARGET_OS_OSX
#define TARGET_OS_OSX 0

static unsigned reads;
static BOOL mapped;
static BOOL g3Read(uintptr_t ptr,void *out,size_t len) {
    reads++;
    assert((ptr==0x1000 || ptr==0x1010) && len==16);
    if (!mapped) return NO;
    memset(out,0,len);
    return YES;
}
#include "MetalStageReads.h"
unsigned runtime_memory_metal_stage(const G3StageRead *spans,unsigned count) {
    for (unsigned i=0;i<count;i++)
        if (!g3Read(spans[i].address,spans[i].out,spans[i].bytes)) return i;
    return count;
}
""" + layout + classifier + r"""
int main(void) { @autoreleasepool {
    assert(!strcmp(g3GeometryShaderReason(NO,NO,NO),"missing-program"));
    assert(!strcmp(g3GeometryShaderReason(NO,YES,NO),"missing-layout"));
    assert(!strcmp(g3GeometryShaderReason(YES,NO,NO),"missing-layout"));
    assert(!strcmp(g3GeometryShaderReason(YES,YES,YES),"layout-rejected"));

    uint64_t key=UINT64_C(0x548e5d41dadafb01);
    uint32_t ud[16]={0x1000};
    uint8_t p[26]={0};
    memcpy(p,"G3L2",4);
    memcpy(p+4,&key,8);
    p[12]=16;
    G3Stage stage={0};
    const char *detail=NULL;
    G3LayoutPlan plan;
    assert(!g3CompileLayout([NSData dataWithBytes:p length:16],key+1,&plan));
    assert(!g3LoadLayout(NULL,ud,&stage,NULL,&detail));
    assert(!strcmp(detail,"malformed-layout") && reads==0);

    p[13]=1;
    assert(g3CompileLayout([NSData dataWithBytes:p length:20],key,&plan));
    assert(!g3SameLayoutReads(NULL,&plan) && !g3SameLayoutReads(&plan,NULL));
    assert(!g3LoadLayout(&plan,ud,&stage,NULL,&detail));
    assert(!strcmp(detail,"descriptor-unmapped") && reads==1);
    mapped=YES;
    stage=(G3Stage){0};
    detail="unmodified";
    assert(g3LoadLayout(&plan,ud,&stage,NULL,&detail));
    assert(!strcmp(detail,"unmodified") && stage.buffers==1 && reads==2);

    p[17]=255; p[18]=16;  // corrupt inline descriptor: no guest read
    assert(!g3CompileLayout([NSData dataWithBytes:p length:20],key,&plan));
    assert(!g3LoadLayout(NULL,ud,&stage,NULL,&detail));
    assert(!strcmp(detail,"malformed-layout") && reads==2);

    p[13]=0; p[15]=1; p[17]=0; p[18]=0; p[20]=4;
    p[19]=0; mapped=NO;
    stage=(G3Stage){0};
    assert(g3CompileLayout([NSData dataWithBytes:p length:26],key,&plan));
    assert(!g3LoadLayout(&plan,ud,&stage,NULL,&detail));
    assert(!strcmp(detail,"attribute-unmapped") && reads==3);
    return 0;
} }
"""
        with tempfile.TemporaryDirectory(prefix="g3-geometry-diag-") as tmp:
            temp = Path(tmp)
            source, binary = temp / "fixture.m", temp / "fixture"
            source.write_text(fixture)
            subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-arch", "arm64", "-fobjc-arc", "-fblocks",
                            "-Wall", "-Wextra", "-Werror", "-I", str(ROOT / "packaging/ios"),
                            str(source), "-framework", "Foundation", "-o", str(binary)], check=True, timeout=30)
            subprocess.run([str(binary)], check=True, timeout=15)


if __name__ == "__main__":
    unittest.main()
