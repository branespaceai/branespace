"""Bounded, process-local scheduling for cooperating file-backed writers.

SQLite still owns exclusion and transaction outcomes. Other processes, direct
SQL, and databases without a stable main filename do not participate here.
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import sys
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from math import ceil
from pathlib import Path
from threading import Condition, get_ident
from time import monotonic
from types import ModuleType

from branespace.data_layer.sqlite.transactions.native import native_sqlite_connection

_LOGGER = logging.getLogger(__name__)
_CORE_ROOT = Path(__file__).resolve().parents[3]
_HOST_MODULE = re.compile(r"branespace(?:\.[A-Za-z_][A-Za-z0-9_]*)+")


class SQLiteWriterAdmissionTimeout(sqlite3.OperationalError):
    """The local writer queue exhausted its admission budget before BEGIN."""


class SQLiteWriterAdmissionReentry(sqlite3.OperationalError):
    """A thread cannot wait for another connection's writer that it owns."""


@dataclass(eq=False, slots=True)
class _Ticket:
    thread_id: int
    admitted_at: float | None = None


@dataclass(slots=True)
class _Entry:
    tickets: deque[_Ticket] = field(default_factory=deque)


class _Registry:
    def __init__(self) -> None:
        self.pid = os.getpid()
        self.condition = Condition()
        self.entries: dict[str, _Entry] = {}


_registry = _Registry()


def _reset_after_fork() -> None:
    global _registry
    # Never acquire a lock inherited from another thread in the parent.
    _registry = _Registry()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_after_fork)


class _WriterAdmission:
    def __init__(
        self,
        connection: sqlite3.Connection,
        timeout_ms: int,
        started: float,
        *,
        set_timeout=None,
        restore_timeout_ms=None,
    ) -> None:
        self._connection = connection
        self._timeout_ms = timeout_ms
        self.started = started
        self.deadline = started + timeout_ms / 1000
        self._restore_required = False
        self._set_timeout = set_timeout
        self._restore_timeout_ms = timeout_ms if restore_timeout_ms is None else restore_timeout_ms

    def _change_timeout(self, milliseconds):
        if self._set_timeout is None:
            self._connection.execute(f"PRAGMA busy_timeout = {milliseconds}")
        else:
            self._set_timeout(milliseconds)

    def begin_timeout(self) -> None:
        remaining = self.deadline - monotonic()
        if self._timeout_ms > 0 and remaining <= 0:
            # Becoming queue head does not renew an expired admission budget.
            raise SQLiteWriterAdmissionTimeout("SQLite writer admission timed out.")
        # SQLite's timeout is expressed in whole milliseconds. A fraction
        # spent acquiring an uncontended local queue leaves the same native
        # timeout tick; do not rewrite and restore PRAGMAs for that fraction.
        remaining_ms = max(0, min(self._timeout_ms, ceil(remaining * 1000)))
        if self._set_timeout is not None and remaining_ms == self._restore_timeout_ms:
            return
        self._restore_required = True
        self._change_timeout(remaining_ms)

    def restore_timeout(self) -> None:
        if self._restore_required:
            self._change_timeout(self._restore_timeout_ms)
            self._restore_required = False


def _file_admission(
    connection: sqlite3.Connection, *, defer_unstarted=False
) -> tuple[str, _WriterAdmission] | None:
    # Duck-typed transaction participants retain their original SQL contract.
    if not isinstance(native_sqlite_connection(connection), sqlite3.Connection):
        return None
    started = monotonic()
    filename = next(
        (row[2] for row in connection.execute("PRAGMA database_list") if row[1] == "main"),
        "",
    )
    if not filename:
        return None
    timeout_ms = int(connection.execute("PRAGMA busy_timeout").fetchone()[0])
    return str(Path(filename).resolve()), _WriterAdmission(
        connection,
        0 if defer_unstarted else timeout_ms,
        started,
        restore_timeout_ms=timeout_ms,
    )


def _remove_ticket(registry: _Registry, key: str, entry: _Entry, ticket: _Ticket) -> None:
    entry.tickets.remove(ticket)
    if not entry.tickets and registry.entries.get(key) is entry:
        del registry.entries[key]
    registry.condition.notify_all()


def _host_site(frame) -> str | None:
    """Use the same loaded-host provenance rule as failure diagnostics.

    Read code coordinates only: no locals, source text, function names or
    arbitrary filenames can become diagnostic output.
    """
    namespace = frame.f_globals
    name = namespace.get("__name__")
    if type(name) is not str or len(name) > 256 or _HOST_MODULE.fullmatch(name) is None:
        return None
    module = sys.modules.get(name)
    if type(module) is not ModuleType or vars(module) is not namespace:
        return None
    filename = frame.f_code.co_filename
    if namespace.get("__file__") != filename:
        return None
    relative_name = name.removeprefix("branespace.")
    source = _CORE_ROOT.joinpath(*relative_name.split("."))
    if Path(filename) not in {source.with_suffix(".py"), source / "__init__.py"}:
        return None
    line = frame.f_lineno
    if type(line) is not int or not 1 <= line <= 1_000_000:
        return None
    return f"{relative_name}:{line}"


def _holder_sites(thread_id: int) -> str:
    sites, frame = [], None
    try:
        frame = sys._current_frames().get(thread_id)
        for _ in range(128):
            if frame is None or len(sites) == 16:
                break
            site = _host_site(frame)
            if site is not None and site not in sites:
                sites.append(site)
            frame = frame.f_back
    except BaseException:
        # Audit hooks or unavailable frame inspection cannot affect admission.
        return "unavailable"
    finally:
        del frame
    return ",".join(sites) or "unavailable"


def _timeout_evidence(entry: _Entry, budget: _WriterAdmission, now: float):
    head = entry.tickets[0]

    # Head residency includes SQLite BEGIN/COMMIT waits. It is not a claim
    # that SQLite itself has granted the process a write lock for this long.
    def elapsed(start):
        return min(2**31 - 1, max(0, int((now - start) * 1000)))

    return (
        "pending" if head.admitted_at is None else "admitted",
        _holder_sites(head.thread_id),
        0 if head.admitted_at is None else elapsed(head.admitted_at),
        elapsed(budget.started),
        len(entry.tickets),
    )


@contextmanager
def queued_writer(
    connection: sqlite3.Connection, *, defer_unstarted=False
) -> Iterator[_WriterAdmission | None]:
    with _queued_writer(
        _file_admission(connection, defer_unstarted=defer_unstarted),
        defer_unstarted=defer_unstarted,
    ) as admission:
        yield admission


def _queued_fixed_writer(connection, *, filename, timeout_ms, set_timeout, defer_unstarted=False):
    """Exact private profile supplied by the selected fixed writer owner."""
    return _queued_writer(
        (
            str(filename),
            _WriterAdmission(
                connection,
                0 if defer_unstarted else timeout_ms,
                monotonic(),
                set_timeout=set_timeout,
                restore_timeout_ms=timeout_ms,
            ),
        ),
        defer_unstarted=defer_unstarted,
    )


@contextmanager
def _queued_writer(admission, *, defer_unstarted=False):
    if admission is None:
        yield None
        return
    key, budget = admission
    if _registry.pid != os.getpid():
        _reset_after_fork()
    registry = _registry
    ticket = _Ticket(thread_id=get_ident())
    entry = None
    timeout_evidence = None
    try:
        with registry.condition:
            entry = registry.entries.setdefault(key, _Entry())
            if any(existing.thread_id == ticket.thread_id for existing in entry.tickets):
                raise SQLiteWriterAdmissionReentry(
                    "Cannot wait for a SQLite writer owned by this thread on another connection."
                )
            entry.tickets.append(ticket)
            registry.condition.notify_all()
            while entry.tickets[0] is not ticket:
                now = monotonic()
                remaining = budget.deadline - now
                if remaining <= 0:
                    if not defer_unstarted:
                        with suppress(BaseException):
                            timeout_evidence = _timeout_evidence(entry, budget, now)
                    raise SQLiteWriterAdmissionTimeout("SQLite writer admission timed out.")
                registry.condition.wait(remaining)
            ticket.admitted_at = monotonic()
        yield budget
    finally:
        # An inherited context cannot touch the parent's potentially locked
        # registry after fork. New child connections use the fresh registry.
        if registry is _registry and registry.pid == os.getpid():
            with registry.condition:
                if entry is not None and registry.entries.get(key) is entry:
                    if ticket in entry.tickets:
                        _remove_ticket(registry, key, entry, ticket)
                    elif not entry.tickets:
                        del registry.entries[key]
        if timeout_evidence is not None:
            # Handlers must not run under the queue condition or retain its
            # expired ticket. Diagnostics never replace the admission failure.
            with suppress(BaseException):
                _LOGGER.warning(
                    "sqlite_writer_admission_timeout holder_state=%s holder_host_sites=%s "
                    "holder_elapsed_ms=%d wait_elapsed_ms=%d queue_depth=%d",
                    *timeout_evidence,
                )
