# Paired Play build audit

After both normal Play links from the same clean Mini worktree/commit:

```sh
python3 -B tools/audit_shared_metal_core.py capture macosx "$MAC_WORK" > "$MAC_RECEIPT"
python3 -B tools/audit_shared_metal_core.py capture iphoneos "$IOS_WORK" > "$IOS_RECEIPT"
python3 -B tools/audit_shared_metal_core.py compare "$MAC_RECEIPT" "$IOS_RECEIPT"
```

Use identical relevant overlay/layout evidence; pass `--required-fetch g3_<program>_<variant>` repeatably on capture and compare if a workload has a known required vertex variant. Both sides must have real AArch64 Mach-O, target-matched binaries, actual linker maps and compiler receipts, Metal 4 and common Replay/resource/backend symbols, and the same combined `shaders.img`. Each link saves a local `shader-image.json` under its SDK work directory. Capture reopens the external image, verifies its identity against the link receipt and reads G3V1 from `graphics/native.plist`. The old embedded `__g3metal` section fails capture. Matching paired G3L2/G3V1 keys and bytes are mandatory, including keys derived from every nonempty vertex layout. The comparison intentionally does **not** require identical compiled binaries or preprocessed byte digests across SDKs; it checks both preprocessed sets and shared first-party dependency identities. Never hand-create a manifest to replace capture for acceptance.

`shared_metal_source_exceptions.json` inventories exact scoped source conditions and count ceilings, including preexisting migration debt. It is not a declaration of zero product algorithm forks. Full preprocessor conditional context is also emitted; Python platform selection output uses AST of common checked build scripts. New or repeated OS conditions fail, and unused approvals can be removed as migration proceeds. Verify renderer/accessibility/lifecycle adapter changes against the matching code, not just this list. No product launch, run counters, iPhone correctness, frame-rate, package signing, or base library used-at-runtime proof is implied. Keep JSON and build inputs local; filenames and digests are sufficient for the handoff.

Omission checks: `python3 -B -m unittest discover -s tests -p 'test_shared_core_guard.py' -v`. The SDK fixture compiles synthetic Screen source through actual clang dependency receipts and preprocesses it for both targets. Standalone command is suitable for post-link/CI invocation; it is not automatically invoked by the build in this tool-only change.

The paired Play audit also requires `LiveShader.cpp` in each link map,
the renderer's live library headers and the native resolver, GCN compiler
and compatibility symbols. Check the separate offline entry and shape
report in [SHADER_COVERAGE.md](../packaging/ios/SHADER_COVERAGE.md).
A missing live translator is an independent failure even if every tested
shader was served by the packaged libraries.
