"""Prepare the same reviewed CPython used by the Linux package on a case-sensitive runner."""

import hashlib
import os
import sys
import tarfile
import urllib.request
from pathlib import Path

root = Path(sys.argv[3]).resolve(strict=True)
sys.path.insert(0, str(root))
from tools.web_shell.linux.python_archive import extract_runtime
from tools.web_shell.linux.python_input import input_for_architecture

stage, result = map(Path, sys.argv[1:3])
target = input_for_architecture(os.uname().machine)
source = stage / "verified-python.tar.zst"
digest = hashlib.sha256()
with urllib.request.urlopen(target.source_url, timeout=60) as remote, source.open("xb") as local:
    while chunk := remote.read(1024 * 1024):
        if local.tell() + len(chunk) > 180 * 1024 * 1024:
            raise ValueError("Oversized Python archive")
        digest.update(chunk)
        local.write(chunk)
if digest.hexdigest() != target.source_sha256:
    raise ValueError("Pinned upstream Python mismatch")
runtime = stage / "runtime"
extract_runtime(source, runtime, architecture=os.uname().machine)
with tarfile.open(result, "x:gz", compresslevel=1) as out:
    out.add(runtime, "runtime")
print("BRANE_GUEST_PACKAGED_PYTHON", target.source_sha256, flush=True)
