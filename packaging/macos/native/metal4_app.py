#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Make a private, local Mac Metal 4 test app from already-built inputs.

No game or shader build is performed. By default the images and bundle are
copied into the app. --thin-sibling instead uses a sealed sibling app's
resources without copying them; the new executable is always self-contained.
"""

import argparse
import ctypes
import errno
import os
from pathlib import Path
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unicodedata


# Reuse the same native GNM / Metal 4 audit as the existing play-test linker.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ios"))
from metal_guard import check_graphics  # noqa: E402


LAUNCHER = r'''
#import <Foundation/Foundation.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#if G3_THIN
static BOOL component(NSString *s) {
    return [s isKindOfClass:NSString.class] && s.length &&
        ![s isEqualToString:@"."] && ![s isEqualToString:@".."] &&
        ![s containsString:@"/"] &&
        [s rangeOfCharacterFromSet:NSCharacterSet.controlCharacterSet].location == NSNotFound &&
        [s lengthOfBytesUsingEncoding:NSUTF8StringEncoding] <= 255;
}

static BOOL entry(NSString *path, BOOL directory, BOOL nonempty) {
    struct stat st;
    return lstat(path.fileSystemRepresentation, &st) == 0 &&
        (directory ? S_ISDIR(st.st_mode) : S_ISREG(st.st_mode)) &&
        (!nonempty || st.st_size > 0);
}

static BOOL safeGame(NSString *game) {
    if (!entry(game, YES, NO)) return NO;
    for (NSString *name in @[@"Pair.plist", @"boot-linked.bin", @"content.bin", @"patches.bin"])
        if (!entry([game stringByAppendingPathComponent:name], NO, YES)) return NO;
    NSDirectoryEnumerator *items = [NSFileManager.defaultManager enumeratorAtPath:game];
    if (!items) return NO;
    for (NSString *name in items) {
        NSString *path = [game stringByAppendingPathComponent:name];
        struct stat st;
        if (lstat(path.fileSystemRepresentation, &st) || !(S_ISDIR(st.st_mode) || S_ISREG(st.st_mode))) return NO;
    }
    return YES;
}
#endif

int main(void) {
    @autoreleasepool {
        NSString *root = NSBundle.mainBundle.bundlePath;
        NSString *resources = [root stringByAppendingPathComponent:@"Contents/Resources"];
        NSString *program = [root stringByAppendingPathComponent:@"Contents/MacOS/play-test"];
#if G3_THIN
        NSString *manifest = [resources stringByAppendingPathComponent:@"ThinResources.plist"];
        if (!entry(manifest, NO, YES)) {
            fprintf(stderr, "Invalid thin resource manifest\n");
            return 1;
        }
        NSDictionary *paths = [NSDictionary dictionaryWithContentsOfFile:manifest];
        NSString *romName = paths[@"rom"], *shaderName = paths[@"shaders"], *gameName = paths[@"game"];
        if (![paths[@"version"] isEqual:@1] || !component(romName) || !component(shaderName) ||
            !component(gameName) || [romName isEqual:shaderName]) {
            fprintf(stderr, "Invalid thin resource manifest\n");
            return 1;
        }
        // Resolve the launcher's own location, then use exactly one fixed sibling.
        // Every component below it must be a real file or directory, never a link.
        NSString *parent = [root.stringByResolvingSymlinksInPath stringByDeletingLastPathComponent];
        NSString *sibling = [parent stringByAppendingPathComponent:@"GOW3-Metal4.app"];
        NSString *contents = [sibling stringByAppendingPathComponent:@"Contents"];
        resources = [contents stringByAppendingPathComponent:@"Resources"];
        NSString *rom = [resources stringByAppendingPathComponent:romName];
        NSString *shaders = [resources stringByAppendingPathComponent:shaderName];
        NSString *bundle = [resources stringByAppendingPathComponent:gameName];
        if (!entry(sibling, YES, NO) || !entry(contents, YES, NO) || !entry(resources, YES, NO) ||
            !entry(rom, NO, YES) || !entry(shaders, NO, YES) || !safeGame(bundle)) {
            fprintf(stderr, "Thin app needs unlinked resources in sibling GOW3-Metal4.app\n");
            return 1;
        }
#else
        NSString *bundle = [resources stringByAppendingPathComponent:@"Game"];
        NSString *rom = [resources stringByAppendingPathComponent:@"rom.img"];
        NSString *shaders = [resources stringByAppendingPathComponent:@"shaders.img"];
#endif
        const char *homeEnv = getenv("HOME");
        NSString *home = homeEnv && *homeEnv ? [[NSFileManager defaultManager]
            stringWithFileSystemRepresentation:homeEnv length:strlen(homeEnv)] : NSHomeDirectory();
        if (!home || ![home isAbsolutePath]) {
            fprintf(stderr, "Cannot determine home directory\n");
            return 1;
        }
        NSString *support = [home stringByAppendingPathComponent:@"Library/Application Support/GOW3-Metal4"];
        NSString *work = [support stringByAppendingPathComponent:@"Work"];
        NSString *user = [support stringByAppendingPathComponent:@"User"];
        NSFileManager *files = NSFileManager.defaultManager;
        NSError *error = nil;
        if (![files createDirectoryAtPath:work withIntermediateDirectories:YES attributes:nil error:&error] ||
            ![files createDirectoryAtPath:user withIntermediateDirectories:YES attributes:nil error:&error] ||
            chdir(work.fileSystemRepresentation) != 0 ||
            setenv("G3_MAC_WINDOW", "1", 1) != 0 ||
            // Preserve the missing draw's offline conversion inputs locally
            // in Work. No file is created on a supported draw.
            setenv("G3_CAPTURE_MISSING", "1", 0) != 0 ||
            setenv("GOW3_GPU_USER_DIR", user.fileSystemRepresentation, 1) != 0) {
            fprintf(stderr, "Cannot prepare local test directory: %s\n", error.localizedDescription.UTF8String ?: "system error");
            return 1;
        }
        // A shell's replay settings must not stop or disable interactive input.
        unsetenv("G3_HOST_FRAMES");
        unsetenv("G3_CAPTURE_INTERVAL");
        unsetenv("G3_BENCH_NO_AUTO_CAPTURE");
        NSString *pair = [bundle stringByAppendingPathComponent:@"Pair.plist"];
#if G3_THIN
        NSDictionary *pins = [NSDictionary dictionaryWithContentsOfFile:pair];
        if (![[pins objectForKey:@"play"] isEqual:[NSNumber numberWithBool:YES]]) {
            fprintf(stderr, "Sibling Pair.plist is not a play build\n");
            return 1;
        }
#endif
        char *args[] = {(char *)program.fileSystemRepresentation, (char *)rom.fileSystemRepresentation,
                        (char *)shaders.fileSystemRepresentation, (char *)pair.fileSystemRepresentation,
                        (char *)bundle.fileSystemRepresentation, (char *)user.fileSystemRepresentation, NULL};
        execv(args[0], args);
        perror("Cannot start play-test");
        return 1;
    }
}
'''


def run(*args):
    subprocess.run(args, check=True)


def clone_file(source, destination):
    """Try macOS's copy-on-write clone; return False if it cannot be used."""
    if sys.platform != "darwin":
        return False
    try:
        clone = ctypes.CDLL(None, use_errno=True).clonefile
    except (AttributeError, OSError):
        return False
    clone.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int)
    clone.restype = ctypes.c_int
    if clone(os.fsencode(source), os.fsencode(destination), 0) == 0:
        return True
    error = ctypes.get_errno()
    if error == errno.EEXIST:
        raise FileExistsError(error, os.strerror(error), str(destination))
    return False


def copy_rom(source, destination):
    """Clone the ROM when possible; otherwise use the existing file copy."""
    if os.path.lexists(destination):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(destination))
    if clone_file(source, destination):
        return
    # clonefile is atomic on supported filesystems. Never overwrite a file if
    # an unsupported filesystem or a concurrent creator left one behind.
    if os.path.lexists(destination):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(destination))
    shutil.copy2(source, destination)


def check_binary(binary):
    """Reject a non-native, old, externally linked or non-Metal-4 replay."""
    arch = subprocess.check_output(["xcrun", "lipo", "-archs", binary], text=True).split()
    # A single slice makes the existing nm and selector checks unambiguous.
    if arch != ["arm64"]:
        raise ValueError("play-test must be a single ARM64 executable")
    header = subprocess.check_output(["xcrun", "otool", "-hv", binary], text=True)
    if not re.search(r"(?m)^MH_MAGIC_64\s+ARM64\s+\S+\s+\S+\s+EXECUTE\b", header):
        raise ValueError("play-test must be a Mach-O executable")
    target = subprocess.check_output(["xcrun", "vtool", "-show-build", binary], text=True)
    platforms = re.findall(r"(?m)^\s*platform\s+(\S+)\s*$", target)
    if platforms != ["MACOS"]:
        raise ValueError("play-test must target macOS")
    if b"G3_MAC_WINDOW\0" not in binary.read_bytes():
        raise ValueError("play-test lacks G3_MAC_WINDOW; rebuild the newer Mac play-test")
    dependencies = subprocess.check_output(["xcrun", "otool", "-L", binary], text=True).splitlines()[1:]
    for line in dependencies:
        dependency = line.strip().split(" (compatibility version", 1)[0]
        if not dependency.startswith(("/System/Library/", "/usr/lib/")):
            raise ValueError("play-test has a non-system dynamic dependency: " + dependency)
    link_map = binary.with_suffix(".map")
    check_graphics(binary, link_map if link_map.is_file() else None)


def check_inputs(rom, shaders, bundle, binary, output):
    for path, label in ((rom, "rom"), (shaders, "shaders"), (binary, "play-test")):
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(label + " must be a nonempty file: " + str(path))
    if not bundle.is_dir():
        raise ValueError("bundle must be a directory: " + str(bundle))
    if output.suffix.lower() != ".app":
        raise ValueError("output must end in .app")
    if os.path.lexists(output):
        raise ValueError("output already exists; choose a new path: " + str(output))
    if not output.parent.is_dir():
        raise ValueError("output parent directory does not exist")
    if output.resolve().is_relative_to(bundle):
        raise ValueError("output cannot be inside the input bundle")
    for root, dirs, files in os.walk(bundle, followlinks=False):
        for name in dirs + files:
            path = Path(root) / name
            if path.is_symlink() or not (path.is_file() or path.is_dir()):
                raise ValueError("bundle must contain only regular files and directories: " + str(path))
    for name in ("Pair.plist", "boot-linked.bin", "content.bin", "patches.bin"):
        path = bundle / name
        if not path.is_file() or not path.stat().st_size:
            raise ValueError("bundle is missing " + name)
    try:
        with (bundle / "Pair.plist").open("rb") as stream:
            pins = plistlib.load(stream)
    except (OSError, ValueError, plistlib.InvalidFileException) as exc:
        raise ValueError("invalid Pair.plist") from exc
    if not isinstance(pins, dict) or pins.get("play") is not True:
        raise ValueError("Pair.plist must be from a play build")
    check_binary(binary)


def no_link(path, directory):
    """Require an actual sibling component, not a symlink or special file."""
    try:
        info = path.lstat()
    except OSError as exc:
        raise ValueError("missing sibling resource: " + str(path)) from exc
    ok = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_size > 0
    if not ok:
        raise ValueError("sibling resource must be an unlinked " +
                         ("directory: " if directory else "nonempty regular file: ") + str(path))


def thin_resources(output, rom, shaders, bundle):
    """Resolve only direct children of the fixed, adjacent app's Resources."""
    if ".." in output.parts:
        raise ValueError("thin output path must not contain ..")
    output = output.expanduser().absolute()
    if not output.parent.is_dir():
        raise ValueError("output parent directory does not exist")
    output = output.parent.resolve() / output.name
    if any(p.name == "GOW3-Metal4.app" for p in output.parents):
        raise ValueError("thin output cannot be inside the original app")
    sibling = output.parent / "GOW3-Metal4.app"
    contents = sibling / "Contents"
    resources = contents / "Resources"
    for directory in (sibling, contents, resources):
        no_link(directory, True)

    def choose(value, default, directory):
        path = Path(default) if value is None else value.expanduser()
        if ".." in path.parts:
            raise ValueError("thin resource path must not contain ..")
        name = path.name
        if (not name or name in (".", "..") or "/" in name or
                len(os.fsencode(name)) > 255 or any(unicodedata.category(c) == "Cc" for c in name)):
            raise ValueError("invalid thin resource name")
        if not path.is_absolute() and len(path.parts) == 1:
            path = resources / name
        if path.absolute().parent.resolve() != resources:
            raise ValueError("thin resources must be direct children of sibling Resources")
        path = resources / name
        no_link(path, directory)
        return path

    rom = choose(rom, "rom.img", False)
    shaders = choose(shaders, "shaders.img", False)
    bundle = choose(bundle, "Game", True)
    if rom == shaders:
        raise ValueError("game image and shader image must be different files")
    return output, rom, shaders, bundle


def build(rom, shaders, bundle, binary, output, *, thin=False):
    binary = binary.expanduser().resolve()
    if thin:
        output, rom, shaders, bundle = thin_resources(output, rom, shaders, bundle)
    else:
        rom, shaders, bundle = (p.expanduser().resolve() for p in (rom, shaders, bundle))
        output = output.expanduser().absolute()
    check_inputs(rom, shaders, bundle, binary, output)

    # mkdir is exclusive: even a concurrent creator or a dangling symlink wins.
    output.mkdir()
    try:
        contents = output / "Contents"
        macos = contents / "MacOS"
        resources = contents / "Resources"
        macos.mkdir(parents=True)
        resources.mkdir()
        if thin:
            with (resources / "ThinResources.plist").open("wb") as stream:
                plistlib.dump({"version": 1, "rom": rom.name, "shaders": shaders.name,
                               "game": bundle.name}, stream)
        else:
            copy_rom(rom, resources / "rom.img")
            shutil.copy2(shaders, resources / "shaders.img")
            shutil.copytree(bundle, resources / "Game")
        play = macos / "play-test"
        shutil.copy2(binary, play)
        play.chmod(play.stat().st_mode | stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
        info = {
            "CFBundleName": "GOW3 Metal4 Optimized" if thin else "GOW3 Metal4 Local Test",
            "CFBundleDisplayName": "GOW3 Metal4 Optimized" if thin else "GOW3 Metal4 Local Test",
            "CFBundleIdentifier": "org.gow3.local-metal4-optimized" if thin else "org.gow3.local-metal4-test",
            "CFBundleExecutable": "GOW3Launcher",
            "CFBundlePackageType": "APPL",
            "CFBundleVersion": "1",
            "CFBundleShortVersionString": "1.0",
            "LSMinimumSystemVersion": "26.0",
            "NSHighResolutionCapable": True,
        }
        with (contents / "Info.plist").open("wb") as stream:
            plistlib.dump(info, stream)
        with tempfile.TemporaryDirectory(prefix="gow3-metal4-launcher-") as folder:
            source = Path(folder) / "launcher.m"
            source.write_text(LAUNCHER)
            command = ["xcrun", "--sdk", "macosx", "clang", "-arch", "arm64", "-mmacosx-version-min=26.0",
                       "-fobjc-arc", "-framework", "Foundation"]
            if thin:
                command.append("-DG3_THIN=1")
            run(*command, source, "-o", macos / "GOW3Launcher")
        run("codesign", "--force", "--sign", "-", "--timestamp=none", play)
        run("codesign", "--force", "--sign", "-", "--timestamp=none", output)
        run("codesign", "--verify", "--deep", "--strict", output)
    except BaseException:
        shutil.rmtree(output)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--play-test", type=Path, required=True, help="prelinked ARM64 Mac play-test")
    parser.add_argument("--thin-sibling", action="store_true", help="use the adjacent GOW3-Metal4.app resources")
    parser.add_argument("--rom", type=Path, help="local game image; in thin mode a sibling Resources child")
    parser.add_argument("--shaders", type=Path, help="local offline shader image; in thin mode a Resources child")
    parser.add_argument("--bundle", type=Path, help="local play Game directory; in thin mode a Resources child")
    parser.add_argument("--output", type=Path, required=True, help="new .app path; never overwritten")
    args = parser.parse_args(argv)
    if not args.thin_sibling and not (args.rom and args.shaders and args.bundle):
        parser.error("full packaging requires --rom, --shaders and --bundle")
    try:
        build(args.rom, args.shaders, args.bundle, args.play_test, args.output, thin=args.thin_sibling)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, "Cannot package local Metal 4 app: " + str(exc) + "\n")
    print("Created local test app:", args.output)
    if args.thin_sibling:
        print("Uses local resources in the adjacent GOW3-Metal4.app; keep the apps together.")
    else:
        print("Private game-derived data is inside this app; do not redistribute it.")


if __name__ == "__main__":
    main()
