#pragma once
#include <stdint.h>
typedef int32_t OSStatus;
typedef uint32_t UInt32;
typedef struct {
 double mSampleRate;
 UInt32 mFormatID,mFormatFlags,mBytesPerPacket,mFramesPerPacket,
        mBytesPerFrame,mChannelsPerFrame,mBitsPerChannel;
} AudioStreamBasicDescription;
typedef struct Buffer {
    void *mUserData,*mAudioData;
    UInt32 mAudioDataBytesCapacity,mAudioDataByteSize;
} *AudioQueueBufferRef;
typedef struct Queue *AudioQueueRef;
typedef void (*OutputCallback)(void *,AudioQueueRef,AudioQueueBufferRef);
enum { kAudioFormatLinearPCM,kAudioFormatFlagIsPacked=1,kAudioFormatFlagIsFloat=2,kAudioFormatFlagIsSignedInteger=4,
       kAudioQueueProperty_IsRunning=5,kAudioQueueErr_QueueInvalidated=-66671 };
OSStatus AudioQueueNewOutput(const AudioStreamBasicDescription *,OutputCallback,void *,void *,void *,UInt32,AudioQueueRef *);
OSStatus AudioQueueAllocateBuffer(AudioQueueRef,UInt32,AudioQueueBufferRef *);
OSStatus AudioQueueDispose(AudioQueueRef,int);
OSStatus AudioQueueEnqueueBuffer(AudioQueueRef,AudioQueueBufferRef,UInt32,void *);
OSStatus AudioQueueStart(AudioQueueRef,void *);
OSStatus AudioQueueReset(AudioQueueRef);
OSStatus AudioQueueStop(AudioQueueRef,int);
OSStatus AudioQueueGetProperty(AudioQueueRef,UInt32,void *,UInt32 *);
