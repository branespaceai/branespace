"""Fixed NuGet verifier and its unchanged upstream notices, captured offline."""

import hashlib
import io
import zipfile
from pathlib import Path

from tools.release_foundation.bundle_io import read_regular_input
from tools.release_foundation.errors import ReleaseValidationError

PACKAGE_URL = (
    "https://api.nuget.org/v3-flatcontainer/nuget.commandline/7.9.0/nuget.commandline.7.9.0.nupkg"
)
PACKAGE_SHA256 = "fb2074e4427bbf8105f9a5c3df6dd77105fb82d696c0fc72fc25da903d1a63b2"
EXECUTABLE_SHA256 = "992d70cac5b06c38efec91806caba64cdcc07e6d963a0959dbbbaf264d33b800"
FILES = {
    "desktop/nuget.exe": (8695632, EXECUTABLE_SHA256),
    "desktop/nuget-NOTICES.txt": (
        53250,
        "722c0c58efe78219970ccce71e58657fdd24ab49bd32987f7f5c6935f9dcdd69",
    ),
}


def validate(contents: dict[str, bytes | None]) -> None:
    for name, (size, digest) in FILES.items():
        raw = contents.get(name)
        if (
            not isinstance(raw, bytes)
            or len(raw) != size
            or hashlib.sha256(raw).hexdigest() != digest
        ):
            raise ReleaseValidationError("The bundled NuGet verifier or notices differ")


def capture(package: Path) -> dict[str, bytes]:
    raw = read_regular_input(package, label="fixed NuGet verifier package")
    if len(raw) != 5142151 or hashlib.sha256(raw).hexdigest() != PACKAGE_SHA256:
        raise ReleaseValidationError("The NuGet package differs from the fixed input")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        contents = {
            "desktop/nuget.exe": archive.read("tools/NuGet.exe"),
            "desktop/nuget-NOTICES.txt": archive.read("NOTICES.txt"),
        }
    validate(contents)
    return contents
