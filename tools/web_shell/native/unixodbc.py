"""Shared exact unixODBC source custody and redistribution payloads for native builds."""

from __future__ import annotations

import io
import json
import tarfile
from email import policy
from email.parser import BytesParser
from pathlib import Path, PurePosixPath

from tools.release_foundation.errors import ReleaseValidationError

UNIXODBC_VERSION = "2.3.14"
UNIXODBC_URL = "https://www.unixodbc.org/unixODBC-2.3.14.tar.gz"
UNIXODBC_SHA256 = "4e2814de3e01fc30b0b9f75e83bb5aba91ab0384ee951286504bb70205524771"

_PYODBC_INFO = "pyodbc-5.3.0.dist-info"


def extract_unixodbc_source(contents: bytes, destination: Path) -> Path:
    prefix = f"unixODBC-{UNIXODBC_VERSION}"
    with tarfile.open(fileobj=io.BytesIO(contents), mode="r:gz") as archive:
        members = archive.getmembers()
        names = [member.name.rstrip("/") for member in members]
        if (
            not members
            or len(members) > 2_000
            or sum(member.size for member in members) > 32 * 1024 * 1024
            or len({name.casefold() for name in names}) != len(names)
        ):
            raise ReleaseValidationError("unixODBC source archive inventory is invalid")
        for member, name in zip(members, names, strict=True):
            path = PurePosixPath(name)
            if (
                not (member.isfile() or member.isdir())
                or path.is_absolute()
                or path.as_posix() != name
                or ".." in path.parts
                or "\\" in name
                or not path.parts
                or path.parts[0] != prefix
            ):
                raise ReleaseValidationError("unixODBC source contains an unsafe archive member")
        destination.mkdir(mode=0o700)
        archive.extractall(destination, filter="data")
    for path in (destination, *destination.rglob("*")):
        path.chmod(0o700 if path.is_dir() or path.stat().st_mode & 0o111 else 0o600)
    return destination / prefix


def source_notice_payloads(
    contents: bytes, *, source: Path, recipe: dict[str, object], metadata_bytes: bytes
) -> dict[str, bytes]:
    changes: dict[str, bytes] = {}
    for name in ("COPYING", "AUTHORS", "README", "libltdl/COPYING.LIB", "libltdl/README"):
        changes[f"{_PYODBC_INFO}/licenses/vendor/unixodbc/{name}"] = (source / name).read_bytes()
    changes[f"{_PYODBC_INFO}/native/unixODBC-{UNIXODBC_VERSION}.tar.gz"] = contents
    changes[f"{_PYODBC_INFO}/native/unixodbc-build.json"] = (
        json.dumps(recipe, indent=2, sort_keys=True) + "\n"
    ).encode()
    metadata = BytesParser(policy=policy.default).parsebytes(metadata_bytes)
    if metadata.get_all("License") != ["MIT"] or metadata.get("License-Expression") is not None:
        raise ReleaseValidationError(
            "pyodbc upstream license metadata differs from the reviewed input"
        )
    del metadata["License"]
    metadata.replace_header("Metadata-Version", "2.4")
    # The complete upstream source also contains GPL tools. Do not label the
    # enlarged derivative MIT-only or bypass the separate public legal review.
    metadata["License-Expression"] = "MIT AND LGPL-2.1-or-later AND GPL-2.0-or-later"
    for name in ("COPYING", "libltdl/COPYING.LIB"):
        metadata["License-File"] = f"vendor/unixodbc/{name}"
    changes[f"{_PYODBC_INFO}/METADATA"] = metadata.as_bytes(
        policy=policy.default.clone(max_line_length=0, utf8=True)
    )
    return changes
