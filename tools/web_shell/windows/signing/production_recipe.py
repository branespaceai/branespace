"""Admit the selected signed-package inputs for a production Chocolatey recipe."""

import hashlib
import json
import os
import re
import stat
import zipfile
from pathlib import Path, PureWindowsPath

ORIGIN = "https://branespace.ai"
RECORDS = (
    "distribution.json",
    "release/shell-compatibility.json",
    "release/compatibility-lock.json",
)


def _unique(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("Ambiguous protected Windows record")
    return value


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def verify_production_archive(
    archive: Path, manifest: dict, revision: int, signer_sha256: list[str]
) -> None:
    """Read protected owner and release records from the descriptor whose bytes were selected."""
    if (
        type(signer_sha256) is not list
        or not 1 <= len(signer_sha256) <= 8
        or any(
            type(pin) is not str or not re.fullmatch("[0-9a-f]{64}", pin) for pin in signer_sha256
        )
        or len(set(signer_sha256)) != len(signer_sha256)
        or not re.fullmatch(
            r"(?:0|[1-9][0-9]{0,3})(?:\.(?:0|[1-9][0-9]{0,3})){2}", manifest["version"]
        )
        or type(revision) is not int
        or not 1 <= revision <= 9999
        or manifest["architecture"] != "x86_64"
    ):
        raise ValueError(
            "Select a stable Windows x64 release, package revision and production signer policy"
        )
    before = archive.lstat()
    if (
        not stat.S_ISREG(before.st_mode)
        or before.st_nlink != 1
        or getattr(before, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or not 0 < before.st_size <= 2 * 1024**3
        or before.st_size != manifest["archive_bytes"]
    ):
        raise ValueError("The selected Windows application archive differs")
    records = {}
    with archive.open("rb") as source:
        if _identity(os.fstat(source.fileno())) != _identity(before) or (
            hashlib.file_digest(source, "sha256").hexdigest() != manifest["archive_sha256"]
        ):
            raise ValueError("The archive differs from the independently selected manifest")
        source.seek(0)
        with zipfile.ZipFile(source) as bundle:
            entries = bundle.infolist()
            if not 1 <= len(entries) <= 32768:
                raise ValueError("Invalid Windows archive inventory")
            for name in RECORDS:
                matches = [
                    e for e in entries if PureWindowsPath(e.filename).as_posix().casefold() == name
                ]
                if len(matches) != 1:
                    raise ValueError("Missing or ambiguous protected Windows record")
                entry = matches[0]
                if (
                    entry.filename != name
                    or entry.flag_bits & 1
                    or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG)
                    or not 0 < entry.file_size <= 4 * 1024**2
                ):
                    raise ValueError("Invalid protected Windows record")
                records[name] = bundle.read(entry)
        if _identity(os.fstat(source.fileno())) != _identity(before):
            raise ValueError("The selected Windows archive changed during inspection")
    distribution, profile, lock = (
        json.loads(records[name], object_pairs_hook=_unique) for name in RECORDS
    )
    expected = {
        "schema": "branespace.application_distribution.v1",
        "origin": ORIGIN,
        "channel": "production",
        "track": "stable",
        "platform": "windows",
        "architecture": "x86_64",
        "installation_owner": "chocolatey",
        "version": manifest["version"],
        "revision": revision,
        "compatibility_sha256": "sha256:" + manifest["compatibility_sha256"],
        "signer_sha256": signer_sha256,
    }
    observed = profile.get("envelope", {}).get("operating_system", {})
    if lock.get("schema_id") == "branespace.desktop_release_inputs.v1":
        host = lock.get("observed_host", {})
        if (
            lock.get("release", {}).get("product") != "branespace"
            or host.get("operating_system") != "windows"
            or host.get("architecture") != "x86_64"
        ):
            raise ValueError("The protected desktop release belongs to a different native host")
    if (
        distribution != expected
        or type(distribution.get("revision")) is not int
        or profile.get("schema_id") != "branespace.web_shell_compatibility.v2"
        or profile.get("schema_version") != 2
        or observed.get("name") != "windows"
        or observed.get("architecture") != "x86_64"
        or lock.get("schema_id")
        not in {"branespace.release_compatibility_lock.v1", "branespace.desktop_release_inputs.v1"}
        or lock.get("schema_version") != 1
        or lock.get("release", {}).get("version") != manifest["version"]
        or profile.get("core", {}).get("compatibility_lock_sha256")
        != "sha256:" + hashlib.sha256(records[RECORDS[2]]).hexdigest()
        or hashlib.sha256(records[RECORDS[1]]).hexdigest() != manifest["compatibility_sha256"]
    ):
        raise ValueError(
            "The protected Windows owner, signer or release differs from the production selection"
        )
