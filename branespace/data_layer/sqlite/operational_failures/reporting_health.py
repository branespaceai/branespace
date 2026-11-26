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
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from branespace.kernel.domain.substrate.operational_failures import (
    REPORTING_STAGES,
    OperationalStatusUnavailable,
    reporting_gap_id,
)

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
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=".reporting-", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
        parent = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def read_reporting_gap(home: Path) -> ReportingGap | None:
    path = Path(home) / _MARKER
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError:
        raise OperationalStatusUnavailable("operational reporting cannot be verified") from None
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

        if coordinates(os.fstat(descriptor)) != coordinates(before) or coordinates(
            path.lstat()
        ) != coordinates(before):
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
    finally:
        os.close(descriptor)


def require_reporting_complete(home: Path) -> None:
    if read_reporting_gap(home) is not None:
        raise OperationalReportingIncomplete("an operational observation could not be recorded")
