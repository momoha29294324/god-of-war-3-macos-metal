# Seekable iOS game volumes

Use one local CUSA01740 build with either game image. Each output directory contains `GOW3-CUSA01740.ipa`, `shaders.img` and its own `romfs.img`. The IPA and shader files are identical across editions. On the device, select the two images from one edition. Only one game image needs to be present.

The compact edition omits the making-of videos and their matching audio and text. In the tested inventory this is 18 sets, or 54 files. The following three patterns are relative to `romfs/EXEC/`.

- `CINEMATICS/BONUS*.BSF`
- `CINEMATICS/BONUS*.TXT`
- `SOUNDS/STREAMS_PS4/CINEMATICS/BONUS*.XVAG`

The other videos, both voice directories, localized WADs, music, levels and DLC remain available to the file system. Omitted paths return `ENOENT`. Use the full edition for the bonus content. These checks cover the data reader. Playback, menus and full campaign behavior still require separate testing.

## Building and verifying both editions

Run from the repository root on an Apple Silicon Mac with the iOS build prerequisites installed. Set `ROOT` to the local build root and `TN` to the TouchNX checkout. Prepare the full `iOS/romfs.img` and `iOS/shaders.img` first. The full image stays read-only during conversion.

```sh
python3 -B packaging/ios/compact.py --root "$ROOT" --touchnx "$TN"
python3 -B packaging/ios/build.py --root "$ROOT" --touchnx "$TN" --compact
python3 -B packaging/ios/verify.py --root "$ROOT" --touchnx "$TN" --compact --host
```

The converter writes a temporary file under `_ios-arm64-build/images/`, publishes `iOS-精简版/romfs.img` and lists omitted files in `_ios-arm64-build/images/compact.json`. The build pairs both game indexes with the same app and publishes the shared files in `iOS/` and `iOS-精简版/`. Run build and verification without `--compact` to prepare a full-only release. The IPA is unsigned.

Verification checks the full inventory against the source, matches every compact file and block range against the full inventory, compares selected decoded blocks, and checks that the shared files match byte for byte. With `--host`, it also exercises the guest file API and runs the Mac volume and Metal checks for both editions. A Mac host test cannot establish iPhone performance or game compatibility.

For small synthetic tests without any game assets, point `TMPDIR` at a writable temporary directory and run

```sh
GOW3_TOUCHNX="$TN" python3 -B -m unittest discover -s tests -p 'test_ios_*.py' -v
```

## On-disk data and reads

The outer image keeps the little-endian DMROMFS1 format. Its sizes and offsets describe physical bytes. The game only sees `romfs/`. The compact image adds `g3/lzfse.index` at a separate root, bounded to 8 MiB. The app checks its SHA-256 digest against the compact entry in `Game/Pair.plist`, in addition to the outer index digest and byte length for each edition.

| Record | Little-endian layout | Meaning |
| --- | --- | --- |
| Header | `<8sIIQQ` | `G3LZFS01`, 524288 bytes per block, file count, block count, total logical bytes of indexed files |
| File | `<QQII` | Absolute payload offset, original length, first block index, block count |
| Block | `<QII` | Offset relative to its file, stored length, CRC-32 of decoded bytes |

The table contains one header, all file records in physical order, then all block records in file order. The reader checks contiguous ranges, counts, lengths, and file boundaries before use. Empty files may share the following file's offset.

WAD and XVAG files at least 128 KiB long use independent 512 KiB blocks, except for `EXEC/WAD/PS4_LE/SHELL.WAD`. Files outside the table use direct reads. If LZFSE yields no savings, the writer stores the original block. A stored length equal to the expected logical block length identifies that case, including a short final block. Both block types must pass CRC-32 before entering the cache. Read failures and decoding errors return `EIO`.

The guest file layer exposes original lengths to `stat`, `fstat` and `SEEK_END`. Reads decode only the requested blocks. A shared eight-slot LRU cache holds up to 4 MiB of decoded data, with a separate input buffer, decoder scratch space and the index. The existing guest file lock serializes cache access. Nothing expands the full image into the device's writable storage.
