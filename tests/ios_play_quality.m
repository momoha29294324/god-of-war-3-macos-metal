// SPDX-License-Identifier: GPL-2.0-or-later
#import "MobileQualitySettings.h"
#import "CameraShake.h"
#import "ColorMenu.h"
#import "SingleSampleMSL.h"
#include <assert.h>

static void settings(void) {
    NSString *suite=NSUUID.UUID.UUIDString;
    NSUserDefaults *defaults=[[NSUserDefaults alloc] initWithSuiteName:suite];
    const unsigned initial[]={1,100,100,100};
    for (unsigned i=0;i<G3ColorCount;++i) {
        const char *key=g3ColorOptions[i].key;
        unsetenv(key);
        assert(g3DisplayDefaults().value[i]==initial[i]);
        assert(g3MobileDisplay(defaults).value[i]==initial[i]);
        for (unsigned n=g3ColorOptions[i].min;n<=g3ColorOptions[i].max;n+=g3ColorOptions[i].step) {
            assert([g3ColorLabel(i,n) containsString:@"默认"]==(n==initial[i]));
            setenv(key,@(n).stringValue.UTF8String,1);
            assert(g3DisplayDefaults().value[i]==n);
            unsetenv(key);
            [defaults setInteger:n forKey:@(key)];
            assert(g3MobileDisplay(defaults).value[i]==n);
        }
        for (NSString *bad in @[@"-1",@"101",@"4",@"1x",@"1000",@" 0"]) {
            setenv(key,bad.UTF8String,1);
            assert(g3DisplayDefaults().value[i]==initial[i]);
        }
        unsetenv(key);
        for (id bad in @[@YES,@"1",@1.5,@4,@101,@(-1)]) {
            [defaults removeObjectForKey:@(key)];
            [defaults setObject:bad forKey:@(key)];
            assert(g3MobileDisplay(defaults).value[i]==initial[i]);
        }
        [defaults setInteger:g3ColorOptions[i].max forKey:@(key)];
    }
    G3DisplaySettings colors=g3MobileDisplay(defaults);
    G3VideoColor mapped=g3VideoColor(1.3f,&colors);
    assert(fabsf(mapped.gamma-1)<.00001f && mapped.boost==2.4f &&
           mapped.contrast==1.3f && mapped.saturation==1.5f);
    unsetenv("GOW3_NO_MSAA");
    unsetenv(G3_CAMERA_SHAKE_KEY);
    assert(g3LaunchQuality().cameraShakePercent==100 && g3MobileQuality(defaults).cameraShakePercent==100);
    for (NSNumber *level in g3CameraShakeLevels()) {
        setenv(G3_CAMERA_SHAKE_KEY,level.stringValue.UTF8String,1);
        assert(g3LaunchQuality().cameraShakePercent==level.unsignedIntValue);
        [defaults setObject:level forKey:G3CameraShakeKey];
        setenv(G3_CAMERA_SHAKE_KEY,"75",1);
        assert(g3MobileQuality(defaults).cameraShakePercent==level.unsignedIntValue);
    }
    for (id bad in @[@NO,@"0",@25.5,@101,@(-25)]) {
        [defaults setObject:bad forKey:G3CameraShakeKey];
        assert(g3MobileQuality(defaults).cameraShakePercent==75);
    }
    setenv(G3_CAMERA_SHAKE_KEY,"0junk",1);
    assert(g3LaunchQuality().cameraShakePercent==100);
    unsetenv(G3_CAMERA_SHAKE_KEY);
    [defaults setInteger:0 forKey:G3CameraShakeKey];
    for (unsigned i=0;i<G3EffectCount;++i) unsetenv(g3EffectKeys[i]);
    assert(g3LaunchQuality().singleSample && g3MobileQuality(defaults).singleSample);
    [defaults setInteger:540 forKey:@"G3ScenePreset"];
    for (unsigned i=0;i<G3EffectCount;++i) {
        NSString *key=@(g3EffectKeys[i]);
        bool enabled=i==G3Shadows || i==G3SSAO || i==G3ReduceTextures;
        assert(g3LaunchQuality().enabled[i]==enabled && g3MobileQuality(defaults).enabled[i]==enabled);
        setenv(g3EffectKeys[i],"0",1);
        assert(!g3MobileQuality(defaults).enabled[i]);
        [defaults setBool:YES forKey:key];
        assert(g3MobileQuality(defaults).enabled[i]);
        assert(!g3LaunchQuality().enabled[i]);
        unsetenv(g3EffectKeys[i]);
        [defaults setBool:NO forKey:key];
        G3PlayQuality q=g3MobileQuality(defaults);
        for (unsigned j=0;j<G3EffectCount;++j)
            assert(q.enabled[j]==(j!=i && (j==G3Shadows || j==G3SSAO || j==G3ReduceTextures)));
        // Defaults may coalesce an equal @NO and @0 on successive writes.
        [defaults removeObjectForKey:key];
        [defaults setObject:@0 forKey:key];
        assert(g3MobileQuality(defaults).enabled[i]==enabled);
        setenv(g3EffectKeys[i],"1",1);
        assert(g3LaunchQuality().enabled[i] && g3MobileQuality(defaults).enabled[i]);
        unsetenv(g3EffectKeys[i]);
        [defaults removeObjectForKey:key];
    }
    for (id bad in @[@YES,@"1",@1.5,@4]) {
        [defaults setObject:bad forKey:G3SamplesKey];
        assert(g3MobileQuality(defaults).singleSample);
    }
    [defaults setInteger:1 forKey:G3SamplesKey];
    setenv("GOW3_NO_MSAA","0",1);
    assert(g3MobileQuality(defaults).singleSample);
    assert(!g3LaunchQuality().singleSample);
    setenv("GOW3_NO_MSAA","1",1);
    [defaults setInteger:2 forKey:G3SamplesKey];
    assert(!g3MobileQuality(defaults).singleSample);
    [defaults setBool:NO forKey:@(g3EffectKeys[G3Shadows])];
    [defaults setBool:NO forKey:@(g3EffectKeys[G3ReduceTextures])];
    g3ResetMobileQuality(defaults);
    for (unsigned i=0;i<G3ColorCount;++i) {
        assert(![defaults objectForKey:@(g3ColorOptions[i].key)]);
        assert(g3MobileDisplay(defaults).value[i]==initial[i]);
    }
    assert(g3MobileQuality(defaults).cameraShakePercent==100);
    assert(g3MobileQuality(defaults).singleSample);
    unsetenv("GOW3_NO_MSAA");
    assert(g3LaunchQuality().singleSample && g3MobileQuality(defaults).singleSample);
    for (unsigned i=0;i<G3EffectCount;++i)
        assert(g3MobileQuality(defaults).enabled[i]==(i==G3Shadows || i==G3SSAO || i==G3ReduceTextures));
    assert([defaults integerForKey:@"G3ScenePreset"]==540);
    [defaults removePersistentDomainForName:suite];
}

static void shake(void) {
    // 90 degrees about Z and a translation. Upper register lanes are unrelated.
    const float original[4][8]={{0,1,0,0,11},{-1,0,0,0,22},{0,0,1,0,33},{4,-8,12,1,44}};
    for (unsigned percent=0;percent<=100;percent+=25) {
        float v[4][8];
        memcpy(v,original,sizeof(v));
        g3ScaleCameraShake(v[0],v[1],v[2],v[3],percent);
        if (percent==100) assert(!memcmp(v,original,sizeof(v)));
        float t=percent/100.f, a=t*M_PI_2;
        float expected[4][4]={{cosf(a),sinf(a)},{-sinf(a),cosf(a)},{0,0,1},{4*t,-8*t,12*t,1}};
        for (unsigned i=0;i<4;i++) {
            for (unsigned j=0;j<4;j++) assert(fabsf(v[i][j]-expected[i][j])<1e-6f);
            assert(!memcmp(v[i]+4,original[i]+4,4*sizeof(float)));
        }
        if (!percent) {
            g3ScaleCameraShake(v[0],v[1],v[2],v[3],50);
            for (unsigned i=0;i<4;i++) for (unsigned j=0;j<4;j++) assert(v[i][j]==(i==j));
        }
    }
}

static void focus(void) {
    float data[20]={1,2,3,4,-1,-2,-3,5,1,6};
    float saved[20];
    memcpy(saved,data,sizeof(data));
    assert(!g3DisableFocus(data,64));
    assert(!memcmp(saved,data,sizeof(data)));
    assert(g3DisableFocus(data,sizeof(data)));
    for (unsigned i=0;i<20;++i)
        assert(data[i]==((i<2 || (i>=4 && i<8)) ? 0 : saved[i]));
    memcpy(data,saved,sizeof(data));
    data[4]=saved[4]=2;
    assert(!g3DisableFocus(data,sizeof(data)));
    assert(!memcmp(saved,data,sizeof(data)));
}

static void samples(void) {
    NSString *input=@"texture2d_ms<float> fs_img4 [[texture(4)]]; "
        "v = fs_img4.read(uint2(p.x, p.y), gl_SampleID % uint(fs_img4.get_num_samples())).bgra;";
    NSString *result=@"texture2d<float, access::read> fs_img4 [[texture(4)]]; "
        "v = fs_img4.read(uint2(p.x, p.y), 0u).bgra;";
    assert([g3SingleSampleMSL(input) isEqual:result]);
    NSString *zero=[input stringByReplacingOccurrencesOfString:@"gl_SampleID" withString:@"0u"];
    assert([g3SingleSampleMSL(zero) isEqual:result]);
    for (NSString *index in @[@"1u", @"_205"]) {
        NSString *loop=[input stringByReplacingOccurrencesOfString:@"gl_SampleID" withString:index];
        loop=[loop stringByReplacingOccurrencesOfString:@"v = " withString:@"v = max(x, "];
        NSString *expected=[result stringByReplacingOccurrencesOfString:@"v = " withString:@"v = max(x, "];
        assert([g3SingleSampleMSL(loop) isEqual:expected]);
    }
    assert(!g3SingleSampleMSL([input stringByReplacingOccurrencesOfString:@"fs_img4.get" withString:@"fs_img3.get"]));
    assert(!g3SingleSampleMSL([input stringByReplacingOccurrencesOfString:@"gl_SampleID" withString:@"2u"]));
    assert(g3SingleSampleMSL(result)==result);
    assert(!g3SingleSampleMSL([input stringByAppendingString:@" x = fs_img4.read(p, 1u);"]));
    assert(!g3SingleSampleMSL(@"texture2d_ms<int> fs_img0 [[texture(0)]];"));
}

int main(void) {
    @autoreleasepool {
        settings();
        shake();
        focus();
        samples();
    }
}
