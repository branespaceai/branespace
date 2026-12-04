"""Prepare and reconcile a CodeSignTool batch offline, without signing credentials."""

from __future__ import annotations

import argparse
import hashlib
import json
import ntpath
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.release_foundation.bundle_io import (
    MAX_RELEASE_INPUT_BYTES,
    canonical_absent_output,
    read_regular_input,
)
from tools.release_foundation.errors import ReleaseValidationError


@dataclass(frozen=True)
class Entry:
    role: str
    file: str
    alias: str
    sha256: str
    size: int


def _status(path: Path, *, directory: bool) -> os.stat_result:
    path = path.absolute()
    if ".." in path.parts:
        raise ValueError("Select a canonical batch path.")
    for part in (*reversed(path.parents), path):
        status = part.lstat()
        if stat.S_ISLNK(status.st_mode) or (
            getattr(status, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError("A batch path contains a link or reparse point.")
        expected = stat.S_ISREG if part == path and not directory else stat.S_ISDIR
        if not expected(status.st_mode):
            raise ValueError("A batch path has the wrong file type.")
    return status


def _read(path: Path, limit: int = MAX_RELEASE_INPUT_BYTES) -> bytes:
    before = _status(path, directory=False)
    if before.st_nlink != 1 or not 1 <= before.st_size <= limit:
        raise ValueError("Expected one bounded, nonempty regular file.")
    data = read_regular_input(path, label="batch input")
    after = _status(path, directory=False)
    if (
        not os.path.samestat(before, after)
        or after.st_nlink != 1
        or after.st_size != before.st_size
        or after.st_mtime_ns != before.st_mtime_ns
        or len(data) != before.st_size
    ):
        raise ValueError("A batch file changed during capture.")
    return data


def _unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate JSON field in the batch selection.")
    return fields


def _name(value: object) -> str:
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,254}", value)
        or ntpath.isreserved(value)
    ):
        raise ValueError("Expected a portable Windows name in the batch selection.")
    return value


def load_selection(path: Path, expected_sha256: str) -> list[Entry]:
    raw = _read(path, limit=128 * 1024)
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("The batch selection differs from the approved SHA-256.")
    rows = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        raise ValueError("A batch must select between one and 100 files.")
    entries = []
    for row in rows:
        if (
            not isinstance(row, dict)
            or not {"role", "file", "alias", "sha256", "bytes"} <= row.keys()
        ):
            raise ValueError("A batch selection entry is incomplete.")
        role, file, alias = (_name(row[key]) for key in ("role", "file", "alias"))
        suffix = Path(file).suffix.lower()
        if suffix not in {".cat", ".ps1", ".nupkg"} or Path(alias).suffix.lower() != suffix:
            raise ValueError("The alias must preserve a supported signing format.")
        digest, size = row["sha256"], row["bytes"]
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Invalid unsigned SHA-256.")
        if type(size) is not int or not 1 <= size <= MAX_RELEASE_INPUT_BYTES:
            raise ValueError("Invalid unsigned file size.")
        entries.append(Entry(role, file, alias, digest, size))
    if len({e.role.casefold() for e in entries}) != len(entries) or len(
        {e.alias.casefold() for e in entries}
    ) != len(entries):
        raise ValueError("Each batch role and alias must be unique on Windows.")
    return entries


def _unsigned(path: Path, entry: Entry) -> bytes:
    data = _read(path, limit=entry.size)
    if len(data) != entry.size or hashlib.sha256(data).hexdigest() != entry.sha256:
        raise ValueError(f"Unsigned input differs for {entry.role}.")
    return data


def _inventory(directory: Path, entries: list[Entry]) -> None:
    _status(directory, directory=True)
    remaining = {entry.alias for entry in entries}
    with os.scandir(directory) as children:
        for child in children:
            if child.name not in remaining:
                raise ValueError("The flat directory contains an unexpected item.")
            remaining.remove(child.name)
    if remaining:
        raise ValueError("The flat directory is missing a selected alias.")


@contextmanager
def _new_files(output: Path, sources: tuple[Path, ...]) -> Iterator[Path]:
    _status(output.parent, directory=True)
    output = canonical_absent_output(output, forbidden_roots=sources)
    with TemporaryDirectory(prefix=".batch-", dir=output.parent) as tmp:
        files = Path(tmp) / "files"
        files.mkdir(mode=0o700)
        yield files
        output.mkdir(mode=0o700)
        files.rename(output / "files")


def check(entries: list[Entry], inputs: Path) -> None:
    _inventory(inputs, entries)
    for entry in entries:
        _unsigned(inputs / entry.alias, entry)
    _inventory(inputs, entries)


def prepare(entries: list[Entry], source: Path, output: Path) -> None:
    _status(source, directory=True)
    with _new_files(output, (source,)) as files:
        for entry in entries:
            data = _unsigned(source / entry.role / entry.file, entry)
            with (files / entry.alias).open("xb") as target:
                target.write(data)
        check(entries, files)


def restore(entries: list[Entry], inputs: Path, returned: Path, output: Path) -> list[dict]:
    check(entries, inputs)
    _inventory(returned, entries)
    unsigned = {e.sha256 for e in entries}
    mapped = []
    signed_sources = {}
    with _new_files(output, (inputs, returned)) as files:
        for entry in entries:
            data = _read(returned / entry.alias)
            digest = hashlib.sha256(data).hexdigest()
            if digest in unsigned:
                raise ValueError(f"The provider returned an unsigned input for {entry.role}.")
            if signed_sources.setdefault(digest, entry.sha256) != entry.sha256:
                raise ValueError("Different approved inputs received the same returned file.")
            directory = files / entry.role
            directory.mkdir(mode=0o700)
            with (directory / entry.file).open("xb") as target:
                target.write(data)
            mapped.append(
                {
                    "role": entry.role,
                    "file": entry.file,
                    "alias": entry.alias,
                    "unsigned_sha256": entry.sha256,
                    "returned_sha256": digest,
                }
            )
        _inventory(returned, entries)
        for item in mapped:
            if (
                hashlib.sha256(_read(returned / item["alias"])).hexdigest()
                != item["returned_sha256"]
            ):
                raise ValueError("A returned file changed during batch restoration.")
    return mapped


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selection", type=Path, required=True)
    parser.add_argument("--sha256", required=True, help="independently approved selection digest")
    actions = parser.add_subparsers(dest="action", required=True)
    stage = actions.add_parser("prepare")
    stage.add_argument("--source", type=Path, required=True)
    stage.add_argument("--output", type=Path, required=True)
    inspect = actions.add_parser("check")
    inspect.add_argument("--inputs", type=Path, required=True)
    collect = actions.add_parser("restore")
    collect.add_argument("--inputs", type=Path, required=True)
    collect.add_argument("--returned", type=Path, required=True)
    collect.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        entries = load_selection(args.selection, args.sha256)
        if args.action == "prepare":
            prepare(entries, args.source, args.output)
        elif args.action == "check":
            check(entries, args.inputs)
        else:
            print(json.dumps(restore(entries, args.inputs, args.returned, args.output), indent=2))
    except (OSError, ValueError, ReleaseValidationError) as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()
