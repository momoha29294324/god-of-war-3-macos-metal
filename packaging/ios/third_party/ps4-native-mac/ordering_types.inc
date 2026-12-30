// The visibility of the renderer's barriers (encoder starts, the renderer's own barriers, the
// barriers between copies and dispatches of one encoder): guest memory is reached through several
// no-copy buffers over the same pages (a 64 MiB window and a buffer spanning windows), i.e. at more
// than one GPU virtual address, and MTL4VisibilityOptionResourceAlias is what makes aliased virtual
// addresses consistent (MTL4CommandEncoder.h). On the M1 Pro the difference is not observable
// (gnm_residency_test TestAliasedViews passes even with execution-only barriers), so this follows
// the header rather than a measurement (docs/metal4-backend.md).
constexpr MTL4VisibilityOptions kGuestVisibility = MTL4VisibilityOptionDevice | MTL4VisibilityOptionResourceAlias;
// Every stage an earlier encoder may have run work in.
constexpr MTLStages kAllStages = MTLStageVertex | MTLStageFragment | MTLStageDispatch | MTLStageBlit;
