"""Exercise the exact upstream CPython executable and stdlib selected by the application."""

import hashlib
import os
import platform
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

here = Path(__file__).resolve().parent
checkout = here.parents[2]
sys.path.insert(0, str(checkout))
from tools.web_shell.linux.python_archive import extract_runtime
from tools.web_shell.linux.python_input import input_for_architecture

architecture = os.uname().machine
target = input_for_architecture(architecture)
with tempfile.TemporaryDirectory(prefix="rd-packaged-") as directory:
    state = Path(directory).resolve()
    archive = state / "source.tar.zst"
    digest = hashlib.sha256()
    with urllib.request.urlopen(target.source_url, timeout=45) as source, archive.open("xb") as out:
        while chunk := source.read(1024 * 1024):
            if out.tell() + len(chunk) > 180 * 1024 * 1024:
                raise ValueError("pinned Python source exceeds the diagnostic bound")
            digest.update(chunk)
            out.write(chunk)
    if digest.hexdigest() != target.source_sha256:
        raise ValueError("pinned Python source hash mismatch")
    runtime = state / "runtime"
    extract_runtime(archive, runtime, architecture=architecture)
    binary = runtime / "bin/python3.14"
    with binary.open("rb") as handle:
        binary_digest = hashlib.file_digest(handle, "sha256").hexdigest()
    with (runtime / "lib/python3.14/subprocess.py").open("rb") as handle:
        module_digest = hashlib.file_digest(handle, "sha256").hexdigest()
    print("PINNED_INPUT", target.source_sha256, "EXECUTABLE", binary_digest,
          "SUBPROCESS_MODULE", module_digest, flush=True)
    result = subprocess.run([str(binary), "-I", "-S", "-B", str(here / "probe.py")],
                            cwd=state, timeout=20, check=False)
    if result.returncode:
        raise SystemExit(result.returncode)
