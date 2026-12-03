"""Prepare and relocate a native Windows Python base from its pinned full ZIP.

Run on native Windows with a fresh output path. No host Python registration,
installer, network access, application signing or release qualification occurs.
This base still needs the exact Core/plugin wheel closure and prepared TLS roots.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
import sysconfig
import time
import zipfile
from contextlib import suppress
from pathlib import Path

from branespace.app.runtime.desktop.files import json_bytes, write_bytes
from branespace.app.runtime.web_shell.runtime_support import host_architecture
from branespace.bootstrap.windows.custody import create_private_directory, private_directory
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.preparation import commands, python_input, tree

_PROBE = r"""
import bz2, compression.zstd, ctypes, json, lzma, platform, sqlite3, ssl, sys, sysconfig, tkinter, zlib
from pathlib import Path
root = Path(sys.argv[2])
assert sys.platform == 'win32' and sysconfig.get_platform() == sys.argv[1]
assert sys.version_info[:3] == (3, 14, 8) and ctypes.sizeof(ctypes.c_void_p) == 8
assert sys.flags.isolated and sys.flags.dont_write_bytecode
assert Path(sys.executable) == root / 'python.exe'
assert Path(sys.prefix) == root and sys.prefix == sys.base_prefix
assert all(Path(p).is_relative_to(root) for p in sys.path)
for module in (bz2, lzma, zlib, compression.zstd):
    assert module.decompress(module.compress(b'Branespace Python probe')) == b'Branespace Python probe'
with sqlite3.connect(':memory:') as db:
    assert db.execute('select 42').fetchone() == (42,)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
window = tkinter.Tk()
try:
    window.withdraw()
    window.update_idletasks()
    assert window.tk.eval('expr {6 * 7}') == '42'
    assert window.tk.call('tk', 'windowingsystem') == 'win32'
    tcl = window.tk.eval('info patchlevel')
    tk = window.tk.call('package', 'provide', 'Tk')
finally:
    window.destroy()
for module in tuple(sys.modules.values()):
    origin = getattr(module, '__file__', None)
    if origin and not origin.startswith('<'):
        assert Path(origin).is_relative_to(root), origin
print(json.dumps({'python': platform.python_version(), 'python_platform': sysconfig.get_platform(),
    'prefix': str(root), 'openssl': ssl.OPENSSL_VERSION, 'sqlite': sqlite3.sqlite_version,
    'tcl': tcl, 'tk': tk, 'isolated': True, 'module_origins_inside_runtime': True}))
"""


def extract_runtime(captured: python_input.PythonInput, runtime: Path) -> None:
    """Materialize captured bytes only; no existing directory or file is adopted."""
    with zipfile.ZipFile(io.BytesIO(captured.contents)) as archive:
        contents = {name: archive.read(name) for name in captured.files}
    tree.write_tree(runtime, {**contents, **{name: None for name in captured.directories}})


def runtime_inventory(runtime: Path) -> dict:
    return tree.inventory(tree.read_tree(runtime))


def relocate_runtime(source: Path, destination: Path) -> Path:
    """Move the exact private staging directory to an unused sibling name."""
    if source.parent != destination.parent:
        raise ReleaseValidationError("Windows runtime relocation requires sibling paths")
    with private_directory(source) as original:
        identity = original.require().identity
    with private_directory(source.parent) as parent:
        retries_left = 10
        while True:
            try:
                with parent.api.opened(
                    parent.handle, source.name, directory=True, removable=True
                ) as handle:
                    if parent.api.facts(handle).identity != identity:
                        raise ReleaseValidationError("Windows runtime changed before relocation")
                    if not parent.api.publish(
                        handle, parent.handle, destination.name, replace=False
                    ):
                        raise ReleaseValidationError(
                            "Windows runtime relocation destination exists"
                        )
                    return destination
            except OSError as error:
                # The native custody API preserves the Windows error number in errno.
                # Windows can briefly deny this move after the Python probe exits.
                if error.errno not in {5, 32, 33} or retries_left == 0:
                    raise
                try:
                    destination.lstat()
                except FileNotFoundError:
                    pass
                else:
                    raise
                retries_left -= 1
                time.sleep(0.05)


def require_native_target(architecture: str) -> python_input.PythonTarget:
    target = python_input.python_target(architecture)
    machines = ("amd64", "x86_64") if architecture == "x86_64" else ("arm64", "aarch64")
    if (
        sys.platform != "win32"
        or sysconfig.get_platform() != target.abi
        or host_architecture().lower() not in machines
    ):
        raise ReleaseValidationError(
            f"Prepare the Windows runtime on native Windows {architecture}"
        )
    return target


def prepare_runtime(*, archive: Path, output: Path, architecture: str = "x86_64") -> Path:
    target = require_native_target(architecture)
    if not output.is_absolute() or output.parent.resolve(strict=True) != output.parent:
        raise ReleaseValidationError("Windows Python output must have a canonical absolute parent")
    if output.exists() or output.is_symlink():
        raise ReleaseValidationError("Windows Python preparation requires a fresh output")
    captured = python_input.inspect_python_input(archive, architecture=architecture)
    create_private_directory(output)
    try:
        original = output / "extracted"
        extract_runtime(captured, original)
        inventory = {**captured.files, **{p: {"directory": True} for p in captured.directories}}
        if runtime_inventory(original) != inventory:
            raise ReleaseValidationError("Extracted Windows Python differs from captured input")
        before = json.loads(
            commands.run_step(
                [str(original / "python.exe"), "-I", "-B", "-c", _PROBE, target.abi, str(original)],
                workspace=output,
                label="python-before-relocation",
                timeout=60,
            )
        )
        runtime = relocate_runtime(original, output / "prepared runtime")
        after = json.loads(
            commands.run_step(
                [str(runtime / "python.exe"), "-I", "-B", "-c", _PROBE, target.abi, str(runtime)],
                workspace=output,
                label="python-after-relocation",
                timeout=60,
            )
        )
        if runtime_inventory(runtime) != inventory:
            raise ReleaseValidationError("Windows Python runtime changed during relocation")
        if {**before, "prefix": str(runtime)} != after:
            raise ReleaseValidationError("Windows Python runtime behavior changed after relocation")
        payload = (json.dumps(inventory, sort_keys=True, separators=(",", ":")) + "\n").encode()
        with private_directory(output) as root:
            tree.write_file(root.api, root.handle, "python-files.json", payload)
        report = {
            "schema": "branespace.windows_python_preparation.v1",
            "qualified": False,
            "publication_eligible": False,
            "python": {
                "version": python_input.PYTHON_VERSION,
                "url": target.url,
                "sha256": target.sha256,
            },
            "architecture": "x64" if architecture == "x86_64" else architecture,
            "files": len(captured.files),
            "directories": len(captured.directories),
            "native_images": len(captured.native_images),
            "inventory_sha256": hashlib.sha256(payload).hexdigest(),
            "runtime": runtime.name,
            "before": before,
            "after": after,
            "dependency_closure_prepared": False,
            "application_tls_prepared": False,
        }
        write_bytes(output / "python-base.json", json_bytes(report))
        return runtime
    except BaseException as error:
        with suppress(Exception):
            write_bytes(
                output / "stopped.json",
                json_bytes(
                    {
                        "qualified": False,
                        "error_type": type(error).__name__,
                        "files_retained": True,
                    }
                ),
            )
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python-archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--architecture", choices=("x86_64", "arm64"), default="x86_64")
    args = parser.parse_args()
    try:
        runtime = prepare_runtime(
            archive=args.python_archive, output=args.output, architecture=args.architecture
        )
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"Windows Python preparation failed: {error}\n")
    print(json.dumps({"qualified": False, "runtime": str(runtime)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
