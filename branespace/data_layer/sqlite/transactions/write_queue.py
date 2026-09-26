"""Bounded, process-local scheduling for cooperating file-backed writers.

SQLite still owns exclusion and transaction outcomes. Other processes, direct
SQL, and databases without a stable main filename do not participate here.
"""

from __future__ import annotations

import os
import sqlite3
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from threading import Condition, get_ident
from time import monotonic


class SQLiteWriterAdmissionTimeout(sqlite3.OperationalError):
    """The local writer queue exhausted its admission budget before BEGIN."""


class SQLiteWriterAdmissionReentry(sqlite3.OperationalError):
    """A thread cannot wait for another connection's writer that it owns."""


@dataclass(eq=False, slots=True)
class _Ticket:
    thread_id: int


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
    def __init__(self, connection: sqlite3.Connection, timeout_ms: int, started: float) -> None:
        self._connection = connection
        self._timeout_ms = timeout_ms
        self.deadline = started + timeout_ms / 1000
        self._restore_required = False

    def begin_timeout(self) -> None:
        remaining = self.deadline - monotonic()
        if self._timeout_ms > 0 and remaining <= 0:
            # Becoming queue head does not renew an expired admission budget.
            raise SQLiteWriterAdmissionTimeout("SQLite writer admission timed out.")
        remaining_ms = max(0, min(self._timeout_ms, int(remaining * 1000)))
        self._restore_required = True
        self._connection.execute(f"PRAGMA busy_timeout = {remaining_ms}")

    def restore_timeout(self) -> None:
        if self._restore_required:
            self._connection.execute(f"PRAGMA busy_timeout = {self._timeout_ms}")
            self._restore_required = False


def _file_admission(connection: sqlite3.Connection) -> tuple[str, _WriterAdmission] | None:
    # Duck-typed transaction participants retain their original SQL contract.
    if not isinstance(connection, sqlite3.Connection):
        return None
    started = monotonic()
    filename = next(
        (row[2] for row in connection.execute("PRAGMA database_list") if row[1] == "main"),
        "",
    )
    if not filename:
        return None
    timeout_ms = int(connection.execute("PRAGMA busy_timeout").fetchone()[0])
    return str(Path(filename).resolve()), _WriterAdmission(connection, timeout_ms, started)


def _remove_ticket(registry: _Registry, key: str, entry: _Entry, ticket: _Ticket) -> None:
    entry.tickets.remove(ticket)
    if not entry.tickets and registry.entries.get(key) is entry:
        del registry.entries[key]
    registry.condition.notify_all()


@contextmanager
def queued_writer(connection: sqlite3.Connection) -> Iterator[_WriterAdmission | None]:
    admission = _file_admission(connection)
    if admission is None:
        yield None
        return
    key, budget = admission
    if _registry.pid != os.getpid():
        _reset_after_fork()
    registry = _registry
    ticket = _Ticket(thread_id=get_ident())
    entry = None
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
                remaining = budget.deadline - monotonic()
                if remaining <= 0:
                    raise SQLiteWriterAdmissionTimeout("SQLite writer admission timed out.")
                registry.condition.wait(remaining)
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
