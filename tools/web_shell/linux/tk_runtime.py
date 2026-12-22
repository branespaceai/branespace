"""Build the pinned Tk with Xft for the prepared Linux desktop runtime.

Only Tk is replaced; the base's Tcl, Python and Tk scripts remain exact. X11,
Xft, fontconfig and their recorded shared-library closure are OS prerequisites.
No download, package installation, display change or qualification occurs here.
The disposable builder needs gcc, make, pkg-config, Xft/X11 development headers,
readelf and ps. It must not be an end user's application installation.
"""

from __future__ import annotations

import hashlib
import io
import json
import platform
import tarfile
from pathlib import Path, PurePosixPath

from tools.release_foundation.bundle_io import read_regular_input, write_file
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.linux import native, python_input

VERSION = "9.0.4"
SOURCES = {
    "tcl": "d0aed49230bc02a65c1e0229e65f34590a4b037ec40d546f32573b467f7551ea",
    "tk": "d7a146d2917eb8b5cc95276dbf0e3d03c7464d2b19c1675357857c989301dbb4",
}
LIBRARY = "lib/libtcl9tk9.0.so"
NOTICE_PATHS = {
    "tcl": (
        "license.terms",
        "pkgs/itcl4.3.8/license.terms",
        "pkgs/thread3.0.6/license.terms",
        "libtommath/LICENSE",
        "compat/zlib/LICENSE",
    ),
    "tk": ("license.terms",),
}
SYSTEM_LIBRARIES = {
    "libXft.so.2",
    "libfontconfig.so.1",
    "libfreetype.so.6",
    "libX11.so.6",
    "libXrender.so.1",
    "libexpat.so.1",
    "libuuid.so.1",
    "libbz2.so.1",
    "libbz2.so.1.0",
    "libpng16.so.16",
    "libxcb.so.1",
    "libXau.so.6",
    "libXdmcp.so.6",
    "libbrotlidec.so.1",
    "libbrotlicommon.so.1",
}
_NEEDED = {
    "libXft.so.2",
    "libfontconfig.so.1",
    "libfreetype.so.6",
    "libX11.so.6",
    "libdl.so.2",
    "libz.so.1",
    "libpthread.so.0",
    "libm.so.6",
    "libc.so.6",
}
_CONFIGURE = (
    "--prefix=/branespace-tk-build",
    "--enable-shared",
    "--disable-zipfs",
    "CC=/usr/bin/gcc",
)

_VERSIONS = {
    "aarch64": {"GLIBC_2.17"},
    "x86_64": {"GLIBC_2.2.5", "GLIBC_2.3", "GLIBC_2.7", "GLIBC_2.14"},
}


def _extract(contents: bytes, name: str, destination: Path) -> Path:
    prefix = name + VERSION
    with tarfile.open(fileobj=io.BytesIO(contents), mode="r:gz") as archive:
        members = archive.getmembers()
        names = [member.name.rstrip("/") for member in members]
        if (
            not members
            or len(members) > 4_000
            or sum(member.size for member in members) > 64 * 1024 * 1024
            or len(set(names)) != len(names)
        ):
            raise ReleaseValidationError("Tcl/Tk source inventory exceeds its bounds")
        for member, entry in zip(members, names, strict=True):
            path = PurePosixPath(entry)
            if (
                not (member.isfile() or member.isdir())
                or member.size < 0
                or path.is_absolute()
                or path.as_posix() != entry
                or ".." in path.parts
                or "\\" in entry
                or not path.parts
                or path.parts[0] != prefix
                or member.mode & 0o7000
                or any(ord(char) < 32 or ord(char) == 127 for char in entry)
            ):
                raise ReleaseValidationError("Tcl/Tk source contains an unsafe archive member")
        destination.mkdir(mode=0o700)
        archive.extractall(destination, filter="data")
    for path in destination.rglob("*"):
        path.chmod(0o700 if path.is_dir() or path.stat().st_mode & 0o111 else 0o600)
    return destination / prefix


def _require_library(facts: dict, *, architecture: str = "aarch64") -> None:
    if (
        set(facts["needed"]) != _NEEDED
        or set(facts["versions"]) != _VERSIONS.get(architecture)
        or facts["search_paths"]
        or facts["sonames"]
    ):
        raise ReleaseValidationError("Tk Xft build differs from its examined native requirements")


def install_tk(
    runtime: Path,
    *,
    tcl_source: Path,
    tk_source: Path,
    workspace: Path,
    provenance: Path,
    architecture: str = "aarch64",
) -> dict:
    """Replace one library only after pinned input and native-output verification."""
    target = python_input.input_for_architecture(architecture)
    if platform.system() != "Linux" or platform.machine() != architecture:
        raise ReleaseValidationError("Tk preparation requires its selected Linux architecture")
    configure = _CONFIGURE + (
        "CFLAGS=-O2 -march=armv8-a"
        if architecture == "aarch64"
        else "CFLAGS=-O2 -march=x86-64 -mtune=generic",
    )
    for directory in (runtime, workspace, provenance):
        native.private_directory(directory)
    sources = {"tcl": tcl_source, "tk": tk_source}
    contents = {
        name: read_regular_input(path, label=name + " source") for name, path in sources.items()
    }
    if any(hashlib.sha256(raw).hexdigest() != SOURCES[name] for name, raw in contents.items()):
        raise ReleaseValidationError("Tcl/Tk source differs from its exact upstream pin")
    library = runtime / LIBRARY
    original = read_regular_input(library, label="base Tk library")
    work = workspace / "tk-xft"
    work.mkdir(mode=0o700)
    trees = {name: _extract(raw, name, work / (name + "-source")) for name, raw in contents.items()}
    sections = []
    for name, tree in trees.items():
        for path in NOTICE_PATHS[name]:
            raw = read_regular_input(tree / path, label="Tcl/Tk notice")
            if not raw.strip() or len(raw) > 64 * 1024:
                raise ReleaseValidationError("Tcl/Tk notice is unavailable")
            sections.append(f"{name}{VERSION}/{path}\n\n".encode() + raw)
    notices = {"TCL-TK.txt": b"\n\n".join(sections)}
    builds = {name: work / (name + "-build") for name in sources}
    for directory in builds.values():
        directory.mkdir(mode=0o700)
    compiler = (
        native.run(["/usr/bin/gcc", "--version"], workspace=work, label="compiler").decode().strip()
    )
    native.run(
        [str(trees["tcl"] / "unix/configure"), *configure],
        workspace=builds["tcl"],
        label="configure",
        timeout=120,
    )
    # The stub archive and tclsh are build inputs, never shipped replacements.
    native.run(
        ["/usr/bin/make", "-j2", "binaries", "libraries"],
        workspace=builds["tcl"],
        label="build",
        timeout=240,
    )
    native.run(
        [
            "/usr/bin/env",
            "LD_LIBRARY_PATH=" + str(builds["tcl"]),
            str(trees["tk"] / "unix/configure"),
            *configure,
            "--with-tcl=" + str(builds["tcl"]),
            "--enable-xft",
        ],
        workspace=builds["tk"],
        label="configure",
        timeout=120,
    )
    native.run(
        ["/usr/bin/make", "-j2", "libtcl9tk9.0.so", "LD_SEARCH_FLAGS=", "CC_SEARCH_FLAGS="],
        workspace=builds["tk"],
        label="build",
        timeout=240,
    )
    built = builds["tk"] / "libtcl9tk9.0.so"
    facts = native.inspect_elf(
        built, workspace=work, label="tk-xft", expected_machine=target.elf_machine
    )
    _require_library(facts, architecture=architecture)
    replacement = read_regular_input(built, label="built Tk library")
    if hashlib.sha256(replacement).hexdigest() != facts["sha256"]:
        raise ReleaseValidationError("Tk library changed after inspection")
    if read_regular_input(library, label="base Tk library") != original:
        raise ReleaseValidationError("Base Tk changed while preparing its replacement")
    recipe = {
        "mode": "R&D Tk Xft preparation",
        "release_qualified": False,
        "publication_eligible": False,
        "license_policy_approved": False,
        "sources": {
            name: {
                "url": f"https://prdownloads.sourceforge.net/tcl/{name}{VERSION}-src.tar.gz",
                "sha256": digest,
                "version": VERSION,
            }
            for name, digest in SOURCES.items()
        },
        "compiler": compiler,
        "configure": list(configure),
        "architecture": architecture,
        "tcl_targets": ["binaries", "libraries"],
        "tk_options": ["--enable-xft", "--with-tcl=<private-tcl-build>"],
        "tk_targets": ["libtcl9tk9.0.so", "LD_SEARCH_FLAGS=", "CC_SEARCH_FLAGS="],
        "font_renderer": "xft",
        "native_image": facts,
        "input_library_sha256": hashlib.sha256(original).hexdigest(),
        "notices": {name: hashlib.sha256(raw).hexdigest() for name, raw in notices.items()},
        "limits": [
            "System X11/Xft/fontconfig libraries and installed fonts are required.",
            "Build observation does not establish a usable display or qualify an OS range.",
        ],
    }
    notices["tk-xft-build.json"] = (json.dumps(recipe, indent=2, sort_keys=True) + "\n").encode()
    if any((provenance / name).exists() or (provenance / name).is_symlink() for name in notices):
        raise ReleaseValidationError("Tk preparation would overwrite provenance")
    for name, raw in notices.items():
        write_file(provenance, name, raw)
    library.write_bytes(replacement)
    library.chmod(0o600)
    return recipe
