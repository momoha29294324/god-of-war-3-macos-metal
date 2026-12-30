"""Synthetic link and shader metadata checks without a game image or device."""
from pathlib import Path
import os
import struct
import tempfile
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
from metal_guard import audit
from supplement import layout, programs


class GraphicsPath(unittest.TestCase):
    symbols = "\n".join("0 T " + name for name in (
        "_g3_submit", "_g3_set_vs", "_g3_set_ps", "-[G3Screen drawGuest:slot:error:]",
        "_g3_walk", "_g3_tile_offsets", "_runtime_memory_dma", "-[G3MetalReplay submit:reason:error:]",
        "-[G3Timeline early:]", "-[G3Timeline feedback:error:]",
        "-[G3MetalPipelines pipelineForKey:descriptor:error:]"))
    selectors = (b"\0newMTL4CommandQueue\0setArgumentTable:atStages:\0useResidencySet:\0"
                 b"newCommandAllocator\0beginCommandBufferWithAllocator:\0addFeedbackHandler:\0"
                 b"newSharedEvent\0signalEvent:value:\0barrierAfterQueueStages:beforeStages:visibilityOptions:\0")

    def test_both_completion_paths_and_ordering_are_linked(self):
        for name in ("-[G3Timeline early:]", "-[G3Timeline feedback:error:]", "_g3_walk"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                audit(self.symbols.replace(name, "unlinked"), "", self.selectors)
        for name in (b"addFeedbackHandler:", b"signalEvent:value:", b"barrierAfterQueueStages:"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                audit(self.symbols, "", self.selectors.replace(name, b"absent"))


    def test_direct(self):
        audit(self.symbols, "/System/Library/Frameworks/Metal.framework/Metal", self.selectors)

    def test_configured_metal4_queue(self):
        configured = self.selectors.replace(b"newMTL4CommandQueue",
                                            b"newMTL4CommandQueueWithDescriptor:error:\0setFeedbackQueue:")
        audit(self.symbols, "", configured)
        for missing in (b"newMTL4CommandQueueWithDescriptor:error:", b"setFeedbackQueue:"):
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                audit(self.symbols, "", configured.replace(missing, b"other"))

    def test_forbidden_renderers(self):
        for symbol, path, selector in (
            ("0 T _vkCmdDraw", "", b""), ("", "obj/libMoltenVK.a(private.o)", b""),
            ("", "obj/libvulkan.dylib", b""), ("", "", b"newCommandQueue\0"),
            ("", "", b"newCommandQueueWithDescriptor:\0"),
        ):
            with self.subTest(example=(symbol, path, selector)), self.assertRaises(ValueError):
                audit(self.symbols + "\n" + symbol, path, self.selectors + selector)

    def test_required_gnm_and_metal_calls(self):
        with self.assertRaises(ValueError):
            audit(self.symbols.replace("_g3_submit", "_other"), "", self.selectors)
        with self.assertRaises(ValueError):
            audit(self.symbols, "", self.selectors.replace(b"useResidencySet:", b"other:"))


class BindingLocations(unittest.TestCase):
    def test_shader_capture_precedence(self):
        with tempfile.TemporaryDirectory() as folder:
            a, b = Path(folder) / "a", Path(folder) / "b"
            a.mkdir()
            b.mkdir()
            shared = "0x0000000000001234_0.spv"
            extra = "0x0000000000005678_1.spv"
            for path in (a / shared, b / shared, b / extra):
                path.touch()
            self.assertEqual(programs(os.pathsep.join([str(a), str(b)])), [a / shared, b / extra])
            self.assertEqual(programs(a), [a / shared])

    def test_sparse_table_beyond_128_words(self):
        offset = 7200
        data = bytearray(offset+1024)
        program = 0x123456789abcdef0
        struct.pack_into("<II", data, 0, 0x41520011, 33)
        data[332:336] = b"0000"
        struct.pack_into("<Q", data, offset, program)
        struct.pack_into("<Q", data, offset+32, 140)
        start = offset+40+140*4+32
        struct.pack_into("<Q", data, start-16, 8)
        data[start:start+4] = b"SRTB"
        self.assertEqual(layout(data, program)[12], 140)

    def test_extract_direct_and_table_descriptors(self):
        offset = 7200
        data = bytearray(offset+256)
        program = 0x1032547698BADCFE
        struct.pack_into("<II", data, 0, 0x41520011, 33)
        data[332:336] = b"0000"
        struct.pack_into("<Q", data, offset, program)
        struct.pack_into("<Q", data, offset+32, 20)
        struct.pack_into("<Q", data, offset-4736, 2)
        struct.pack_into("<4HB", data, offset-6480, 8, 9, 10, 11, 15)
        struct.pack_into("<4HB", data, offset-6480+44, 16, 17, 18, 19, 15)
        start = offset+40+20*4+32
        struct.pack_into("<Q", data, start-16, 68)
        data[start:start+4] = b"SRTB"
        struct.pack_into("<16I", data, start+4, 1, 2, 4, 32, 16, 4, 33, 17,
                         4, 34, 18, 4, 35, 19, 3, 0)
        expected = struct.pack("<4sQBBBBBBHBBH", b"G3L2", program, 20, 2, 0, 0, 0, 255, 8, 0, 2, 32)
        self.assertEqual(layout(data, program), expected)
        data[offset-6480+17] = 1
        self.assertIsNone(layout(data, program))
