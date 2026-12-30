# SPDX-License-Identifier: GPL-2.0-or-later
"""Clang, not a filename glob, decides the dependencies of each target."""
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import tempfile


@lru_cache(maxsize=4096)
def _digest(path, identity):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def digest(path):
    path = Path(path)
    st = path.stat()
    return _digest(path, (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns))


def dependencies(output):
    # -MT always supplies the simple target "obj"; quoted/space filenames
    # are make-escaped, not a list of whitespace-separated paths.
    target, sep, body = output.replace('\\\n', ' ').partition(':')
    if not sep or target != 'obj':
        raise ValueError('invalid clang dependency record')
    names = shlex.split(body, comments=False)
    if not names:
        raise ValueError('empty clang dependency record')
    return sorted({str(Path(n.replace('$$', '$')).absolute()) for n in names})


@lru_cache(maxsize=8)
def compiler_version(compiler):
    return subprocess.check_output([compiler, '--version'], text=True).splitlines()[0]


def identity(flags, files):
    args = list(map(str, flags))
    inputs = set(map(str, files))
    if '-isysroot' in args:
        sdk = Path(args[args.index('-isysroot') + 1])
        inputs.update(str(sdk / name) for name in ('SDKSettings.json','SDKSettings.plist')
                      if (sdk / name).is_file())
    return {'flags':args, 'compiler':compiler_version(args[0]),
            'files':{p:digest(p) for p in sorted(inputs)}}


def compile_object(flags, src, obj, generators=()):
    """Receipt includes real target args, SDK identity, generator and transitive includes."""
    receipt = obj.with_suffix('.inputs.json')
    recipe = [*generators, Path(__file__).resolve()]
    try:
        saved = json.loads(receipt.read_text())
        if (str(src.absolute()) in saved['dependencies'] and digest(obj)==saved['object']
                and identity(flags,[*recipe,*saved['dependencies']])==saved['inputs']):
            return obj
    except (OSError, ValueError, KeyError, TypeError):
        pass
    with tempfile.TemporaryDirectory(dir=obj.parent) as d:
        dep = Path(d)/'object.d'
        new = Path(d)/'object.o'
        subprocess.run([*flags, '-MMD','-MT','obj','-MF',dep,'-c',src,'-o',new],check=True)
        paths = dependencies(dep.read_text())
        data = dict(dependencies=paths, inputs=identity(flags,[*recipe,*paths]),object=digest(new))
        tmp = Path(d)/'inputs.json'
        tmp.write_text(json.dumps(data, sort_keys=True))
        new.replace(obj)
        tmp.replace(receipt)
    return obj
