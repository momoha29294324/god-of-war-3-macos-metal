# SPDX-License-Identifier: GPL-2.0-or-later
"""Verify the graphics path of the linked executable, including static dependencies."""
import re
import subprocess


def audit(symbols, dependencies, selectors):
    if re.search(r'(?i:vulkan|moltenvk)|renderer_vk|\b_?(?:vk(?:Create|GetInstance|Queue|Cmd|Destroy|Enumerate)|MVK)[A-Z]',
                 symbols + "\n" + dependencies):
        raise ValueError("Mobile graphics must not include a Vulkan implementation")
    linked = {line.split(maxsplit=2)[-1] for line in symbols.splitlines() if line.strip()}
    for symbol in ("_g3_submit", "_g3_set_vs", "_g3_set_ps", "_g3_walk", "_g3_tile_offsets",
                   "_runtime_memory_dma", "-[G3Screen drawGuest:slot:error:]",
                   "-[G3MetalReplay submit:reason:error:]", "-[G3Timeline early:]",
                   "-[G3Timeline feedback:error:]", "-[G3MetalPipelines pipelineForKey:descriptor:error:]"):
        if symbol not in linked:
            raise ValueError(f"Missing native GNM implementation {symbol}")
    if (b"newMTL4CommandQueue\0" not in selectors and
            not (b"newMTL4CommandQueueWithDescriptor:error:\0" in selectors and
                 b"setFeedbackQueue:\0" in selectors)):
        raise ValueError("Missing Metal 4 operation newMTL4CommandQueue")
    for selector in (b"setArgumentTable:atStages:", b"useResidencySet:",
                     b"newCommandAllocator", b"beginCommandBufferWithAllocator:", b"addFeedbackHandler:",
                     b"newSharedEvent", b"signalEvent:value:", b"barrierAfterQueueStages:beforeStages:visibilityOptions:"):
        if selector + b"\0" not in selectors:
            raise ValueError(f"Missing Metal 4 operation {selector!r}")
    if re.search(rb'\x00newCommandQueue(?:With(?:MaxCommandBufferCount|Descriptor):)?\x00', selectors):
        raise ValueError("Legacy Metal command queue in mobile graphics")


def check_graphics(binary, link_map=None):
    symbols = subprocess.check_output(["xcrun", "nm", binary], text=True)
    dependencies = subprocess.check_output(["xcrun", "otool", "-L", binary], text=True)
    if link_map:
        dependencies += link_map.read_bytes().split(b"# Sections:", 1)[0].decode(errors="replace")
    audit(symbols, dependencies, binary.read_bytes())
