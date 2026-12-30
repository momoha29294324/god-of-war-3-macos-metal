// SPDX-License-Identifier: GPL-2.0-or-later
// A real shared Metal BC1 texture, padded WAD rows and two 8x8 microtiles.
#import "TextureCapture.h"
#import "TextureTraceUI.h"
#include <assert.h>

enum { width=36, height=8, pitch=64, columns=9, rows=2, bytes=8 };
static uint8_t source[rows][columns+1][bytes],raw[1024],uploaded[rows][columns][bytes];
static uint8_t padded[4096];
static const uintptr_t address=0x10000;
static NSURL *report;
NSURL *g3TraceReportURL(void) { return report; }
int runtime_memory_metal_snapshot(uintptr_t at,void *dest,uint64_t size) {
    if (at==address+4096) {
        assert(size==sizeof(padded));
        memcpy(dest,padded,size);
        return 1;
    }
    assert(at==address && size==sizeof(raw));
    memcpy(dest,raw,size);
    return 1;
}
bool g3TraceWad(const void *entry,uint64_t offset,void *out,size_t size,char *name,size_t capacity) {
    assert(entry==source && offset==26 && size==sizeof(source)-bytes && capacity>=9);
    memcpy(out,source,size);
    strcpy(name,"test.wad");
    return true;
}
static NSDictionary *readReport(void) {
    return [NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfURL:report] options:0 error:NULL];
}

int main(int argc,char **argv) {
    @autoreleasepool {
        assert(argc==2);
        report=[NSURL fileURLWithPath:@(argv[1])];
        uint32_t tiler[15]={[1]=2,[2]=1,[3]=columns,[4]=rows,[9]=64,[12]=1,[13]=512,[14]=2};
        uint32_t box[6]={0,0,0,columns,rows,1};
        uint64_t regs[16]={[7]=(uintptr_t)tiler,[1]=(uintptr_t)box,[6]=address,[2]=(uintptr_t)source,[8]=10};
        assert(!g3TraceRequest() && g3TraceStart() && !g3TraceStart());
        regs[1]=1;
        g3TraceTiler(regs);
        assert(!g3TraceCounts().tiles);
        regs[1]=(uintptr_t)box;
        g3TraceRead(source,regs[2],sizeof(source),0);
        g3TraceRead(NULL,regs[2]+3,1,0);
        g3TraceTiler(regs);
        G3TextureOrigin o=g3TraceLookup(address,sizeof(raw));
        assert(o.partial && !o.entry);
        assert(g3TraceRequest());
        g3TraceStop();
        assert(!g3TraceClaim() && !atomic_load(&g3TraceActive));

        id<MTLDevice> device=MTLCreateSystemDefaultDevice();
        assert(device.supportsBCTextureCompression);
        MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBC1_RGBA
            width:width height:height mipmapped:NO];
        desc.storageMode=MTLStorageModeShared;
        desc.usage=MTLTextureUsageShaderRead;
        id<MTLTexture> image=[device newTextureWithDescriptor:desc];
        assert(image);
        const unsigned xOffsets[]={0,1,4,5,16,17,20,21,64};
        for (unsigned y=0;y<rows;y++) for (unsigned x=0;x<columns;x++) {
            memset(source[y][x],x+columns*y,bytes);
            memcpy(uploaded[y][x],source[y][x],bytes);
            memcpy(raw+bytes*(xOffsets[x]+2*y),source[y][x],bytes);
        }
        uint32_t t[8]={address>>8,35<<20,(width-1)|((height-1)<<14),(9u<<28)|(13<<20),(pitch-1)<<13};
        for (int pass=0;pass<3;pass++) {
            if (pass!=2) {
                assert(g3TraceStart() && !g3TraceCounts().tiles);
                g3TraceRead(source,regs[2]-2,82,24);
                g3TraceRead(source,regs[2]+80,80,106);
                g3TraceTiler(regs);
                g3TraceWrite(address+2,256,G3TraceDMA);
                o=g3TraceLookup(address,sizeof(raw));
                assert(o.entry==source && o.writer==G3TraceDMA && o.offset==26 && !o.partial);
            }
            assert(g3TraceCaptureNow() && !g3TraceCaptureNow());
            assert(g3TraceClaim() && !g3TraceClaim() && !g3TraceCaptureNow());
            g3TraceStop();
            assert(g3TraceState()==G3TraceCapturing);
            if (pass==1) uploaded[1][8][0]^=1;
            [image replaceRegion:MTLRegionMake2D(0,0,width,height) mipmapLevel:0 withBytes:uploaded bytesPerRow:columns*bytes];
            G3TextureCapture *capture=[G3TextureCapture new];
            [capture observe:image descriptor:t fragment:YES slot:2];
            [capture observe:image descriptor:t fragment:YES slot:3];
            [capture exportAfterDrain];
            assert(g3TraceState()==G3TraceSaved && !atomic_load(&g3TraceActive));
            NSDictionary *r=readReport();
            assert([r[@"compared"] intValue]==1 && [r[@"wadRanges"] intValue]==(pass!=2));
            NSDictionary *m=r[@"textures"][0];
            if (pass!=2) assert([m[@"wadVsGuest"] boolValue] && [m[@"wad"] isEqual:@"test.wad"]);
            else assert([m[@"source"] isEqual:@"unknown"] && !m[@"wadVsGuest"]);
            assert([m[@"guestVsMetal"] boolValue]==(pass==0));
            if (pass) assert(([m[@"firstDifferentBlockXY"] isEqual:@[@8,@1]]));
        }
        // Three visible tile columns with a fourth reserved by POW2PAD.
        // A distinct block in the second tile row exposes a wrong pitch.
        assert(g3TraceCaptureNow() && g3TraceClaim());
        desc.width=68; desc.height=36;
        id<MTLTexture> wide=[device newTextureWithDescriptor:desc];
        uint8_t linear[9][17][8]={0};
        linear[8][0][0]=padded[2048]=0x55;
        [wide replaceRegion:MTLRegionMake2D(0,0,68,36) mipmapLevel:0 withBytes:linear bytesPerRow:17*8];
        uint32_t wideDesc[8]={(address+4096)>>8,35<<20,67|(35<<14),(9u<<28)|(13<<20)|(1u<<25),95<<13};
        G3TextureCapture *wideCapture=[G3TextureCapture new];
        [wideCapture observe:wide descriptor:wideDesc fragment:YES slot:2];
        [wideCapture exportAfterDrain];
        NSDictionary *item=readReport()[@"textures"][0];
        assert([item[@"tileColumns"] intValue]==4 && [item[@"guestVsMetal"] boolValue]);
        assert(g3TraceStart());
        g3TraceBindingFailure(t,YES,6,2,-1,image,YES);
        assert([readReport()[@"failure"][@"slot"] intValue]==6 && !readReport()[@"textures"]);
        assert([readReport()[@"failure"][@"rejectedColorSource"] boolValue]);
        assert(g3TraceCaptureNow() && g3TraceClaim());
        assert(!g3TraceCounts().reads && !g3TraceCounts().tiles);
        [[G3TextureCapture new] exportAfterDrain];
        assert(g3TraceState()==G3TraceEmpty && [readReport()[@"compared"] intValue]==0);
        puts("TextureTrace: BC1 Metal round trip, source ranges, overwrite, mismatch, failure and empty frame OK");
    }
}
