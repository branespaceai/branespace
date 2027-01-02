"""Negative local coverage evidence, never canonical failure or recovery truth.

Every reporting loss rotates this bounded marker. Acknowledgements live only in
the selected canonical history, bind an exact snapshot, and never delete it.
Legacy empty markers remain readable without inventing their missing diagnosis.
"""

import hashlib
import json
import os
import re
import stat
import tempfile
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from time import sleep
from uuid import uuid4

from branespace.kernel.domain.substrate.operational_failures import (
    REPORTING_STAGES,
    OperationalStatusUnavailable,
    reporting_gap_id,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

_MARKER = "operational-status-unavailable"


class OperationalReportingIncomplete(OperationalStatusUnavailable):
    """Historical reporting coverage is incomplete."""


@dataclass(frozen=True)
class ReportingGap:
    identity: str
    stage: str
    report_digest: str | None
    diagnostics: tuple[str, str, str] = ("unavailable", "unavailable", "unavailable")
    report_reference: str | None = None


def reporting_reference(value):
    if value is not None and (
        type(value) is not str
        or re.fullmatch(
            r"(?:capability-invocation|job|run|event):(?:[0-9a-f]{32}|[0-9a-f]{64}|"
            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
            value,
        )
        is None
    ):
        raise ValueError("invalid reporting operation reference")
    return value


def _diagnostics(value):
    if (
        type(value) not in (tuple, list)
        or len(value) != 3
        or any(type(item) is not str or not 1 <= len(item) <= 4096 for item in value)
    ):
        raise ValueError("invalid reporting diagnostics")
    families, sites, codes = value
    if any(
        item
        not in {
            "unavailable",
            "TimeoutError",
            "FileNotFoundError",
            "PermissionError",
            "ConnectionError",
            "OSError",
            "ValueError",
            "TypeError",
            "KeyError",
            "IndexError",
            "LookupError",
            "ArithmeticError",
            "AssertionError",
            "RuntimeError",
            "Exception",
            "BaseException",
        }
        for item in families.split(",")
    ):
        raise ValueError("invalid reporting exception family")
    if sites != "unavailable" and any(
        re.fullmatch(
            r"(?:app|data_layer|kernel|surfaces|bootstrap)(?:\.[A-Za-z_][A-Za-z0-9_]*)+:[0-9]{1,7}",
            item,
        )
        is None
        for item in sites.split(",")
    ):
        raise ValueError("invalid reporting host site")
    if re.fullmatch(r"[A-Za-z0-9_:,.-]{1,1024}", codes) is None:
        raise ValueError("invalid reporting storage code")
    return tuple(value)


def mark_reporting_unavailable(
    home: Path,
    *,
    stage="unknown",
    report_digest=None,
    diagnostics=("unavailable", "unavailable", "unavailable"),
    report_reference=None,
) -> None:
    if stage not in REPORTING_STAGES:
        raise ValueError("invalid reporting stage")
    if report_digest is not None:
        reporting_gap_id(report_digest)
    path = Path(home) / _MARKER
    data = json.dumps(
        {
            "version": 1,
            "nonce": uuid4().hex,
            "stage": stage,
            "report_digest": report_digest,
            "report_reference": reporting_reference(report_reference),
            "diagnostics": _diagnostics(diagnostics),
        },
        sort_keys=True,
    ).encode()
    # Atomic replacement cannot expose a partly written healthy/acknowledged cut.
    # Independent writers may supersede one another, but each creates a new gap.
    if os.name == "nt":
        with _windows_home(path, writable=True) as (api, parent):
            _publish(path, data)
            api.flush(parent)
        return
    _publish(path, data)
    parent = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


def _temporary_identity(path: Path):
    info = path.lstat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_mode, info.st_nlink


def _publish(path: Path, data: bytes) -> None:
    temporary = original = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=".reporting-", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if os.name == "nt":
            # A reader can briefly deny deletion of the previous marker. Retry
            # only the refused rename of this same flushed file, never a flush.
            original = _temporary_identity(temporary)
            for delay in (0.002, 0.004, 0.008, 0.016):
                try:
                    os.replace(temporary, path)
                except PermissionError as error:
                    if getattr(error, "winerror", None) not in (5, 32):
                        raise
                    sleep(delay)
                    if _temporary_identity(temporary) != original:
                        raise
                else:
                    temporary = None
                    return
        os.replace(temporary, path)
        temporary = None
    finally:
        # Never clean up a different file now occupying the temporary name.
        with suppress(FileNotFoundError):
            if temporary is not None and (
                original is None or _temporary_identity(temporary) == original
            ):
                temporary.unlink()


@contextmanager
def _windows_home(path: Path, *, writable: bool):
    """Retain the no-reparse ancestors, including the home being flushed."""
    from branespace.data_layer.common.native_files.windows import _parts
    from branespace.data_layer.common.native_files.windows_api import WindowsDatabaseApi

    try:
        parts = _parts(path)
    except CoreStorageUnavailable:
        # The reporting fallback handles filesystem failures as OSError.
        raise OSError("operational reporting path is unavailable") from None
    api = WindowsDatabaseApi()
    with ExitStack() as stack:
        parent = None
        for index, name in enumerate(parts[:-1]):
            parent = stack.enter_context(
                api.opened(
                    parent, name, directory=True, writable=writable and index == len(parts) - 2
                )
            )
            if index == 0:
                api.local_volume(parent)
        yield api, parent


def _read_windows_marker(path: Path) -> ReportingGap | None:
    import msvcrt

    with _windows_home(path, writable=False) as (api, parent):
        try:
            handle = api.open(parent, path.name, directory=False)
        except FileNotFoundError:
            return None
        try:
            api.no_named_streams(handle, api.facts(handle))
            descriptor = msvcrt.open_osfhandle(handle, os.O_BINARY | os.O_NOINHERIT | os.O_RDONLY)
        except BaseException:
            api.close(handle)
            raise
        # The CRT owns the handle. It denies deletion and writers through the read.
        try:
            return _read_marker(path, descriptor)
        finally:
            os.close(descriptor)


def read_reporting_gap(home: Path) -> ReportingGap | None:
    path = Path(home) / _MARKER
    try:
        if os.name == "nt":
            return _read_windows_marker(path)
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        try:
            return _read_marker(path, descriptor)
        finally:
            os.close(descriptor)
    except OSError:
        raise OperationalStatusUnavailable("operational reporting cannot be verified") from None


def _read_marker(path: Path, descriptor: int) -> ReportingGap:
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode) or before.st_size > 8192:
            raise ValueError
        data = os.read(descriptor, 8193)

        def coordinates(item):
            return (
                item.st_dev,
                item.st_ino,
                item.st_size,
                item.st_mtime_ns,
                item.st_ctime_ns,
                item.st_mode,
            )

        # Windows keeps the whole path pinned, and stat and fstat have different
        # ctime semantics. Compare the same descriptor before and after the read.
        if (
            len(data) != before.st_size
            or coordinates(os.fstat(descriptor)) != coordinates(before)
            or (os.name != "nt" and coordinates(path.lstat()) != coordinates(before))
        ):
            raise ValueError
        identity = hashlib.sha256(json.dumps(coordinates(before)).encode() + data).hexdigest()
        if not data:
            return ReportingGap(identity, "unknown", None)
        record = json.loads(data)
        fields = {"version", "nonce", "stage", "report_digest", "diagnostics"}
        if (
            type(record) is not dict
            or set(record) not in (fields, fields | {"report_reference"})
            or type(record["version"]) is not int
            or record["version"] != 1
            or type(record["nonce"]) is not str
            or len(record["nonce"]) != 32
            or any(c not in "0123456789abcdef" for c in record["nonce"])
            or record["stage"] not in REPORTING_STAGES
        ):
            raise ValueError
        digest = record["report_digest"]
        if digest is not None:
            reporting_gap_id(digest)
        return ReportingGap(
            identity,
            record["stage"],
            digest,
            _diagnostics(record["diagnostics"]),
            reporting_reference(record.get("report_reference")),
        )
    except ValueError, TypeError, OSError:
        raise OperationalStatusUnavailable("operational reporting evidence is invalid") from None


def require_reporting_complete(home: Path) -> None:
    if read_reporting_gap(home) is not None:
        raise OperationalReportingIncomplete("an operational observation could not be recorded")
