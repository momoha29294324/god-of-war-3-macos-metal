# SPDX-License-Identifier: GPL-2.0-or-later
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
import shader_inventory as si


def program(ident, stage, usage=b"", code=b"\0"*8):
    # A v7 program, with an 8 byte gap between the instructions and the footer.
    header = bytearray(60 if stage == 0 else 40)
    header[3] = len(usage)//4
    header.extend(usage)
    header.extend(bytes(96-len(header)))
    struct.pack_into("<II", header, 8, len(header), 0xffffffff)
    instructions = si.sc.TOKEN + struct.pack("<I", 2) + code
    return header + instructions + bytes(8) + struct.pack("<8sIIQI", b"OrbShdr\7", 16<<8 | stage<<2, 0, ident, 0)


def wad(vs=1, ps=2, code=bytes(8)):
    a = program(vs, 1, code=code)
    b = program(ps, 0, b"\0\3\4\1")
    package = bytearray(97)
    struct.pack_into("<II4xI", package, 48, len(a), len(b), 0x12345678)
    struct.pack_into("<I", package, 0, 0x10008)
    package.extend(a+b)
    return (struct.pack("<HHI56s", 1, 0, len(package), b"12345678_00000000")
            + package + bytes(-len(package)%16))


class Inventory(unittest.TestCase):
    def scan(self, data):
        return si.inventory([(name, len(blob), lambda blob=blob: iter((blob,))) for name, blob in data])

    def test_abi_usage_and_unaligned_stages_without_any_cache(self):
        result = self.scan([("other/scene.WAD", wad())])
        self.assertEqual(len(result["programs"]), 2)
        record = result["programs"]["0000000000000002"]
        self.assertEqual(record["stage"], "fragment")
        self.assertEqual(record["usage"], [[0, 3, 4, 1]])
        self.assertEqual(record["sites"][0]["package"], "12345678_00000000")
        self.assertEqual(result["programs"]["0000000000000001"]["stage"], "vertex")

    def test_duplicate_optional_conflict_and_unknown(self):
        result = self.scan([("EXEC/DLC/DLC1/a.wad", wad()), ("b.wad", wad()),
                            ("c.wad", wad(code=b"x"*8)), ("extra.pkg", b"OrbShdr\7")])
        self.assertEqual(result["files"][0]["scope"], "optional")
        self.assertEqual(len(result["programs"]["0000000000000002"]["sites"]), 3)
        self.assertEqual({x["id"] for x in result["conflicts"]}, {"0000000000000001"})
        self.assertEqual(result["files"][-1]["unparsed"], [0])
        self.assertIn("unknown-format", result["files"][-1]["gaps"])

    def test_cross_chunk_and_unreadable(self):
        data = program(3, 1)
        def bad():
            raise OSError("unreadable")
        for i in [99, 119, 121, len(data)-1]:
            result = si.inventory([("s.dat", len(data), lambda: iter([data[:i], data[i:]])), ("x", 5, bad)])
            self.assertEqual(len(result["programs"]["0000000000000003"]["sites"]), 1)
            self.assertEqual(result["files"][0]["unparsed"], [])
            self.assertIn("unreadable", result["files"][1]["gaps"])
