"""Compile a trusted DNF module with the EL10 system interpreter without importing it."""

import importlib.util
import marshal
import py_compile
import sys
from pathlib import Path


def compile_caches(source: Path, installed_source: str, destination: Path) -> None:
    if sys.implementation.cache_tag != "cpython-312" or sys.version_info[:2] != (3, 12):
        raise ValueError("DNF4 requires the EL10 CPython 3.12 bytecode ABI")
    source_hash = importlib.util.source_hash(source.read_bytes())
    for level in (0, 1, 2):
        cache = Path(importlib.util.cache_from_source(installed_source, optimization=level or ""))
        output = destination / cache.name
        if output.exists() or output.is_symlink():
            raise ValueError("DNF4 bytecode output must be new")
        py_compile.compile(
            str(source),
            cfile=str(output),
            dfile=installed_source,
            doraise=True,
            optimize=level,
            invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH,
        )
        raw = output.read_bytes()
        if (
            raw[:4] != importlib.util.MAGIC_NUMBER
            or int.from_bytes(raw[4:8], "little") != 3
            or raw[8:16] != source_hash
            or marshal.loads(raw[16:]).co_filename != installed_source
        ):
            raise ValueError("Unexpected DNF4 cache representation")
        output.chmod(0o644)


if __name__ == "__main__":
    compile_caches(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]))
