"""Stand-in for the parts of TouchNX tools/resource_files.py used here, on top of nxnative (MIT)."""
import json, os
from pathlib import Path
from . import dmromfs
from .romfs_image import read_index

BLOCK = 8 << 20


class Span:
    """Un fichier entier, ou une tranche [offset, offset+size) d'une image."""
    def __init__(self, path, offset=0, size=None):
        self.path = Path(path)
        self.offset = offset
        self.size = self.path.stat().st_size - offset if size is None else size

    def chunks(self):
        left = self.size
        with self.path.open("rb") as f:
            f.seek(self.offset)
            while left:
                b = f.read(min(left, BLOCK))
                if not b:
                    raise ValueError(f"Fichier tronqué : {self.path}")
                left -= len(b)
                yield b

    def identity(self):
        return [str(self.path.resolve()), self.offset, self.size, *dmromfs.file_identity(self.path)]


def safe(name):
    parts = name.split("/")
    return bool(name) and "\0" not in name and all(p not in ("", ".", "..") for p in parts)


def dm_entries(image):
    return {n: Span(image, off, size) for n, (isdir, off, size) in read_index(image).items() if not isdir}


def pack(output, files):
    """files: {guest path: Span}. Writes a DMROMFS1 image and its .inputs.json record."""
    tree = {}
    for name, span in files.items():
        if not safe(name):
            raise ValueError("Chemin refusé : " + name)
        node = tree
        *folders, leaf = name.split("/")
        for p in folders:
            node = node.setdefault(p, {})
            if not isinstance(node, dict):
                raise ValueError("Fichier et dossier du même nom : " + name)
        if leaf in node:
            raise ValueError("Doublon : " + name)
        node[leaf] = span
    ents = [[b"", tree, True, 0, 0]]
    i = 0
    while i < len(ents):
        _, node, isdir, _, _ = ents[i]
        if isdir:
            kids = sorted(((k.encode(), v) for k, v in node.items()), key=lambda kv: kv[0])
            ents[i][3], ents[i][4] = len(ents), len(kids)
            ents.extend([k, v, isinstance(v, dict), 0, 0] for k, v in kids)
        i += 1
    before = {n: s.identity() for n, s in files.items()}

    def copy(span, out):
        n = 0
        for b in span.chunks():
            out.write(b); n += len(b)
        return n
    output = Path(output)
    part = dmromfs.write(ents, str(output), copy)
    if {n: s.identity() for n, s in files.items()} != before:
        os.unlink(part)
        raise ValueError("Une source a changé pendant l'écriture")
    os.replace(part, output)
    Path(str(output) + ".inputs.json").write_text(json.dumps({"image": dmromfs.file_identity(output), "inputs": before}))
