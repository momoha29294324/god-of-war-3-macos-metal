// SPDX-License-Identifier: GPL-2.0-or-later
#import <Foundation/Foundation.h>

/* Reads the package label only. Launch still checks the full image and pins. */
NSString *G3ShaderFingerprint(NSURL *graphics);
typedef NS_ENUM(NSInteger,G3VolumeKind) {
    G3VolumeUnknown, G3VolumeGame, G3VolumeGraphics, G3VolumeMatchingGraphics
};
/* No full payload read; identifies content and, for graphics, cheap Pair match. */
G3VolumeKind G3ProbeVolume(NSURL *url, NSDictionary *pins);
/* Checks the signed candidate metadata; launch verifies all consumed data. */
NSData *G3GraphicsImageSHA256(NSURL *url);
BOOL G3VerifyGraphicsCandidate(NSURL *url,NSDictionary *pins);

/* Returns the selected ROM format, optional artwork and paired Metal libraries.
 * The app never expands a game volume into its writable container. */
NSDictionary *G3ReadVolumes(NSURL *game, NSURL *graphics, NSDictionary *pins, NSString **problem);

/* A new Play Pair names a signed pipeline resource under the common Game directory.
 * Use the same resource directory for both internal resolutions. */
NSDictionary *G3ReadVolumesWithBundle(NSURL *game,NSURL *graphics,NSDictionary *pins,
                                      NSURL *bundleGame,NSString **problem);
