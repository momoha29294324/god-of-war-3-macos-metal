# SPDX-License-Identifier: GPL-2.0-or-later
"""Content-addressed iPhoneOS Metal 4 libraries for individual live shaders."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading

try:
    from .metal_exports import _records
except ImportError:
    from metal_exports import _records

_FLAGS = ('-target', 'air64-apple-ios26.0', '-std=metal4.0', '-fno-fast-math')
_LOCKS = tuple(threading.Lock() for _ in range(256))


def _run(*args):
    return subprocess.run(['xcrun', '-sdk', 'iphoneos', *args], check=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.decode().strip()


class PrebakeMetal:
    def __init__(self, cache: Path):
        self.cache = Path(cache)
        metal = Path(_run('--find', 'metal'))
        metallib = Path(_run('--find', 'metallib'))
        self.metal, self.metallib = metal, metallib
        self.sdk = _run('--show-sdk-path')
        stat = metal.stat()
        libstat = metallib.stat()
        identity = {
            'format': 2, 'target': 'iphoneos', 'flags': _FLAGS,
            'metal': str(metal), 'metal_stat': [stat.st_size, stat.st_mtime_ns],
            'metallib': [str(metallib), libstat.st_size, libstat.st_mtime_ns],
            'version': _run('metal', '--version'),
            'metallib_version': _run('metallib', '--version'),
            'sdk_path': self.sdk,
            'sdk_version': _run('--show-sdk-version'),
            'sdk_build': _run('--show-sdk-build-version'),
            'environment': {k: os.environ.get(k) for k in ('DEVELOPER_DIR', 'TOOLCHAINS', 'SDKROOT')},
        }
        self.identity = json.dumps(identity, sort_keys=True, separators=(',', ':')).encode()

    @staticmethod
    def _validate(path, stage):
        records = _records(path.read_bytes())
        if len(records) != 1 or records[0][:2] != ('g3_live', stage):
            raise ValueError('Metal library must export only g3_live with the requested stage')

    def compile(self, source: bytes, stage: str) -> Path:
        if not isinstance(source, bytes):
            raise TypeError('source must be bytes')
        if stage not in ('vertex', 'fragment', 'compute'):
            raise ValueError('unsupported Metal stage')
        key = hashlib.sha256(self.identity + b'\0' + stage.encode() + b'\0' + source).hexdigest()
        dest = self.cache / key[:2] / (key + '.metallib')
        with _LOCKS[int(key[:2], 16)]:
            dest.parent.mkdir(parents=True, exist_ok=True)
            # Lock the pair across processes: metadata and library form one cache entry.
            with (dest.parent / (key + '.lock')).open('a+b') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                return self._compile_locked(source, stage, dest)

    def _compile_locked(self, source, stage, dest):
        receipt = dest.with_suffix('.json')
        try:
            data = dest.read_bytes()
            meta = json.loads(receipt.read_text())
            if meta != {'sha256': hashlib.sha256(data).hexdigest()}:
                raise ValueError('Metal cache digest mismatch')
            self._validate(dest, stage)
            return dest
        except (OSError, ValueError, TypeError):
            pass
        with tempfile.TemporaryDirectory(prefix='metal-', dir=dest.parent) as temp:
            temp = Path(temp)
            src, air, out = temp / 'shader.metal', temp / 'shader.air', temp / 'shader.metallib'
            src.write_bytes(source)
            subprocess.run([str(self.metal), '-isysroot', self.sdk, *_FLAGS,
                            '-c', str(src), '-o', str(air)], check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            subprocess.run([str(self.metallib), str(air), '-o', str(out)], check=True, env={**os.environ, 'SDKROOT': self.sdk},
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self._validate(out, stage)
            meta = temp / 'receipt.json'
            meta.write_text(json.dumps({'sha256': hashlib.sha256(out.read_bytes()).hexdigest()}))
            os.replace(out, dest)
            os.replace(meta, receipt)
        return dest
