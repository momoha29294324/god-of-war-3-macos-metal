// SPDX-License-Identifier: GPL-2.0-or-later
// Exercise the same Objective-C reader used in the app against private local images.
#import "Volumes.h"

int main(int argc, const char **argv) {
    @autoreleasepool {
        BOOL compact = argc == 5 && !strcmp(argv[4], "--compact");
        BOOL play = argc == 6 && !strcmp(argv[4], "--play");
        if (argc != 4 && !compact && !play) return 2;
        NSString *edition = compact ? @"compact" : @"romfs";
        NSURL *rom = [NSURL fileURLWithPath:@(argv[1])];
        NSURL *gpu = [NSURL fileURLWithPath:@(argv[2])];
        NSDictionary *pins = [NSDictionary dictionaryWithContentsOfFile:@(argv[3])];
        NSString *problem = nil;
        if (play) {
            NSDictionary *assets = G3ReadVolumes(rom,gpu,pins,&problem);
            NSString *kind = !assets ? @"reject" : [assets[@"part"] boolValue] ? @"part" :
                             [assets[@"compact"] boolValue] ? @"compact" : @"full";
            if (![kind isEqualToString:@(argv[5])] || (!assets && !problem.length)) {
                NSLog(@"Expected %s, got %@ (%@)",argv[5],kind,problem);
                return 10;
            }
            if (assets && (![G3ShaderFingerprint(gpu) isEqual:pins[@"seed_fingerprint"]] ||
                           ![assets[@"native"] length])) return 11;
            printf("Mobile volume: %s\n",argv[5]);
            return 0;
        }
        if (!pins || G3ReadVolumes(gpu, rom, pins, &problem) || ![problem containsString:@"romfs.img"]) return 3;
        if (G3ReadVolumes(rom, rom, pins, &problem) || ![problem containsString:@"shaders.img"]) return 4;
        for (NSString *key in @[edition, @"shaders", @"sfo", @"shell", @"art", @"library",
                                @"meta", @"display", @"programs"]) {
            NSMutableDictionary *bad = pins.mutableCopy;
            if ([bad[key] isKindOfClass:NSDictionary.class]) {
                NSMutableDictionary *volume = [bad[key] mutableCopy];
                volume[@"index"] = [NSMutableData dataWithLength:32];
                bad[key] = volume;
            } else {
                bad[key] = [NSMutableData dataWithLength:32];
            }
            problem = nil;
            if (G3ReadVolumes(rom, gpu, bad, &problem) || problem.length == 0) {
                NSLog(@"Incorrectly accepted a mismatched %@", key);
                return 5;
            }
        }
        NSMutableDictionary *withoutEdition = pins.mutableCopy;
        [withoutEdition removeObjectForKey:edition];
        if (G3ReadVolumes(rom, gpu, withoutEdition, &problem)) return 7;
        if (compact) {
            NSMutableDictionary *bad = pins.mutableCopy;
            NSMutableDictionary *volume = [pins[edition] mutableCopy];
            volume[@"table"] = [NSMutableData dataWithLength:32];
            bad[edition] = volume;
            if (G3ReadVolumes(rom, gpu, bad, &problem) || ![problem containsString:@"romfs.img"]) return 8;
            bad[@"romfs"] = pins[edition];
            [bad removeObjectForKey:edition];
            if (G3ReadVolumes(rom, gpu, bad, &problem)) return 9;
        }
        NSDictionary *assets = G3ReadVolumes(rom, gpu, pins, &problem);
        if (![assets[@"programs"] count] || ![assets[@"art"] length] || ![assets[@"library"] length] ||
            [assets[@"compact"] boolValue] != compact) {
            NSLog(@"Rejected the matching pair: %@", problem);
            return 6;
        }
        printf("Volumes verified (%s), %d mismatches rejected, %lu programs, %lu Metal bytes\n",
               compact ? "compact" : "full", compact ? 14 : 12,
               (unsigned long)[assets[@"programs"] count], (unsigned long)[assets[@"library"] length]);
        return 0;
    }
}
