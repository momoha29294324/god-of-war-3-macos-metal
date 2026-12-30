// SPDX-License-Identifier: GPL-2.0-or-later
#include <AudioToolbox/AudioToolbox.h>
#include "runtime.h"
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

enum { NeedNextPacket = 'g3mp' };

struct Mp3Decoder {
    AudioConverterRef converter;
    uint32_t rate, channels, samples;
    bool first;
    AudioStreamPacketDescription packet;
    /* Largest supported Layer III frame, including its optional padding byte. */
    unsigned char bytes[144 * 320000 / 32000 + 1];
};

Mp3Decoder *runtime_mp3_open(void) { return calloc(1,sizeof(Mp3Decoder)); }
void runtime_mp3_close(Mp3Decoder *d) {
    if (d && d->converter) AudioConverterDispose(d->converter);
    free(d);
}
void runtime_mp3_reset(Mp3Decoder *d) {
    if (d && d->converter) {
        AudioConverterReset(d->converter);
        d->first=true;
    }
}

typedef struct {
    Mp3Decoder *decoder;
    const unsigned char *data;
    UInt32 size;
} Input;

static OSStatus feed(AudioConverterRef converter, UInt32 *packets, AudioBufferList *buffers,
                     AudioStreamPacketDescription **desc, void *opaque) {
    (void)converter;
    Input *in=opaque;
    /* AJM supplies one frame per call. Zero packets with noErr would end the
     * entire stream when the converter asks for lookahead on the first frame. */
    if (!in->data || !*packets) { *packets=0; return NeedNextPacket; }
    Mp3Decoder *d=in->decoder;
    /* The converter can retain both buffers until its next input callback. */
    memcpy(d->bytes,in->data,in->size);
    d->packet=(AudioStreamPacketDescription){0,0,in->size};
    *packets=1;
    buffers->mNumberBuffers=1;
    buffers->mBuffers[0]=(AudioBuffer){d->channels,in->size,d->bytes};
    if (desc) *desc=&d->packet;
    in->data=NULL;
    return noErr;
}

int runtime_mp3_decode(Mp3Decoder *d,const unsigned char *data,int size,float *pcm,int max_samples,int *channels) {
    Mp3Frame frame;
    if (!d || !data || size<4 || !pcm || !channels || max_samples<1 ||
        runtime_mp3_parse(data,size,0,1,&frame) || frame.frame_size>(unsigned)size || frame.frame_size>sizeof d->bytes ||
        !frame.num_channels || frame.num_channels>2 || frame.samples_per_channel>(unsigned)max_samples) return -1;
    if (!d->converter || d->rate!=frame.sample_rate || d->channels!=frame.num_channels ||
        d->samples!=frame.samples_per_channel) {
        if (d->converter) { AudioConverterDispose(d->converter); d->converter=NULL; }
        d->rate=frame.sample_rate;
        d->channels=frame.num_channels;
        d->samples=frame.samples_per_channel;
        AudioStreamBasicDescription src={.mFormatID=kAudioFormatMPEGLayer3,.mSampleRate=d->rate,
            .mChannelsPerFrame=d->channels,.mFramesPerPacket=d->samples};
        AudioStreamBasicDescription dst={.mFormatID=kAudioFormatLinearPCM,.mSampleRate=d->rate,
            .mFormatFlags=kAudioFormatFlagsNativeFloatPacked,.mBitsPerChannel=32,.mChannelsPerFrame=d->channels,
            .mBytesPerPacket=d->channels*4,.mBytesPerFrame=d->channels*4,.mFramesPerPacket=1};
        if (AudioConverterNew(&src,&dst,&d->converter)) return -1;
        d->first=true;
    }
    Input source={d,data,(UInt32)frame.frame_size};
    UInt32 samples=d->samples;
    AudioBufferList output={1,{{d->channels,samples*d->channels*4,pcm}}};
    OSStatus status=AudioConverterFillComplexBuffer(d->converter,feed,&source,&samples,&output,NULL);
    if ((status!=noErr && status!=NeedNextPacket) || source.data) return -1;
    if (samples!=d->samples) {
        /* AudioToolbox strips the decoder delay on startup. Restore the AJM
         * frame boundary so its gapless skip removes that delay only once. */
        if (!d->first || samples!=d->samples-MP3_DECODER_DELAY) return -1;
        size_t lead=MP3_DECODER_DELAY*d->channels;
        memmove(pcm+lead,pcm,samples*d->channels*sizeof(*pcm));
        memset(pcm,0,lead*sizeof(*pcm));
    }
    d->first=false;
    *channels=(int)d->channels;
    return (int)d->samples;
}
