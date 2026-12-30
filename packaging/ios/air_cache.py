# SPDX-License-Identifier: GPL-2.0-or-later
"""Private cache of Metal argument reflection only. Never caches a coverage decision."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import aux_layout
from incremental_coverage import ProofStore, canonical, digest
import metal_exports
from sign_coverage import file_digest


class AirCache(ProofStore):
    # One record for the complete set of g3_live argument tables.
    record_limit = 32 << 20

    @classmethod
    def local(cls):
        return cls(Path.home() / "Library/Caches/gow3-ios-air", create=True)

    def library(self, bank, blob):
        access = "compute" if bank in ("guest", "supplement") else False
        return self.reflect(bank, digest(blob), 1,
                            lambda: metal_exports.inspect_library(blob, with_access=access))

    def _tools(self):
        files = [Path(__file__), Path(metal_exports.__file__), Path(aux_layout.__file__),
                 aux_layout.HEADER, Path(__file__).with_name("prebake_index.py"),
                 Path(__file__).with_name("shader_package.py"), Path(metal_exports._metal_opt())]
        return digest(canonical(dict(files=[file_digest(path) for path in files],
                                     python=sys.version, developer_dir=os.getenv("DEVELOPER_DIR", ""),
                                     xcode=subprocess.check_output(["xcodebuild", "-version"], text=True))))

    def reflect(self, bank, content, count, compute):
        start = time.monotonic()
        label = "library" if count == 1 else "libraries"
        key = dict(air_bank=bank, content=content, tools=self._tools())
        try:
            self.path(key).lstat()
        except FileNotFoundError:
            print(f"AIR {bank}: inspecting {count} {label}", flush=True)
            result = compute()
            if key["tools"] != self._tools():
                raise ValueError("Metal reflection tools changed during inspection")
            # Normalize integer slot keys before authenticating canonical JSON.
            self._put_verified(key, json.loads(json.dumps(result)))
            action = "inspected"
        else:
            result = self.get(key)
            for entry in result.values():
                for field in ("textures", "buffer_names"):
                    if field in entry:
                        entry[field] = {int(k): v for k, v in entry[field].items()}
                for kind, slots in entry.get("access", {}).items():
                    entry["access"][kind] = {int(k): v for k, v in slots.items()}
            action = "reused"
        print(f"AIR {bank}: {action} {count} {label} in {time.monotonic()-start:.2f}s", flush=True)
        return result
