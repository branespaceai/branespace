"""Negative projection completeness marker; never canonical failure truth.

The marker can only withhold healthy status after a report could not be made
durable. It contains no failure, target, action, diagnostic or authority data.
There is deliberately no automatic clearing operation: replay alone cannot
prove that an unrecorded observation was recovered, especially concurrently.
"""

import os
from pathlib import Path

from branespace.kernel.domain.substrate.operational_failures import OperationalStatusUnavailable

_MARKER = "operational-status-unavailable"


def mark_reporting_unavailable(home: Path) -> None:
    path = Path(home) / _MARKER
    try:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    parent = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


def require_reporting_complete(home: Path) -> None:
    try:
        (Path(home) / _MARKER).lstat()
    except FileNotFoundError:
        return
    except OSError:
        raise OperationalStatusUnavailable("operational reporting cannot be verified") from None
    raise OperationalStatusUnavailable("an operational observation could not be recorded")
