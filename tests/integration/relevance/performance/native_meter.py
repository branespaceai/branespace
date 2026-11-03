"""Disposable, single-thread native accounting without wrapping driver handles.

Install before fixture/provider construction and keep enabled through cleanup.
``driver`` is normally pyodbc; its Connection/Cursor methods must emit CPython
C-call profile events. Disable ODBC pooling before the first connection: otherwise
successful connect calls describe driver handles, not proven physical opens.
No SQL, bindings, connection strings, result rows, or exception messages are kept.
This measures client dispatches, not wire round trips or server-side work.
"""

import re
import sys
import threading
import time
from collections import Counter
from contextlib import ExitStack, contextmanager
from pathlib import Path
from threading import RLock, get_ident
from unittest.mock import patch


def _sqlserver_plan_nodes(xml):
    """Keep operator/index counters, never statement text, bindings or result data."""
    from xml.etree import ElementTree

    nodes = []
    for node in ElementTree.fromstring(xml).findall(".//{*}RelOp"):
        counters = node.findall("./{*}RunTimeInformation/{*}RunTimeCountersPerThread")
        targets = node.findall("./{*}IndexScan/{*}Object") + node.findall(
            "./{*}TableScan/{*}Object"
        )
        for target in targets:
            value = {"operation": node.attrib["PhysicalOp"]}
            value.update(
                (key.lower(), target.attrib[key])
                for key in ("Table", "Index")
                if key in target.attrib
            )
            for source, name in (("ActualRows", "rows"), ("ActualRowsRead", "rows_read")):
                if counters and all(source in counter.attrib for counter in counters):
                    value[name] = sum(float(counter.attrib[source]) for counter in counters)
            nodes.append(value)
    return nodes


def sqlserver_statement_plan(operator, query):
    """Replay one captured read using operator SHOWPLAN authority; return metadata only."""
    from branespace.data_layer.sqlserver.database.connection import open_connection, owned_cursor
    from branespace.data_layer.sqlserver.database.statements import _execute, execute

    nodes = []
    with open_connection(operator) as connection:
        execute(connection, "SET STATISTICS XML ON")
        try:
            with owned_cursor(connection) as cursor:
                _execute(connection, cursor, *query)
                while True:
                    if cursor.description is not None:
                        values = cursor.fetchall()
                        if cursor.description[0][0] == "Microsoft SQL Server 2005 XML Showplan":
                            for value in values:
                                nodes.extend(_sqlserver_plan_nodes(value[0]))
                    if not cursor.nextset():
                        break
        finally:
            execute(connection, "SET STATISTICS XML OFF")
    if not nodes:
        raise AssertionError("SQL Server returned no table-access statement-plan evidence.")
    return nodes


class NativeMeasurementError(RuntimeError):
    """The observer could not establish a complete measurement."""


_COMMANDS = frozenset(
    (
        "SELECT",
        "WITH",
        "INSERT",
        "UPDATE",
        "DELETE",
        "MERGE",
        "EXEC",
        "DECLARE",
        "SET",
        "BEGIN",
        "COMMIT",
        "ROLLBACK",
        "SAVE",
        "IF",
        "CREATE",
        "ALTER",
        "DROP",
        "GRANT",
        "DENY",
        "REVOKE",
        "TRUNCATE",
        "USE",
    )
)
_METHODS = frozenset(
    (
        "close",
        "cursor",
        "execute",
        "executemany",
        "fetchone",
        "fetchmany",
        "fetchall",
        "nextset",
        "commit",
        "rollback",
        "getinfo",
        "setinputsizes",
        "setoutputsize",
        "cancel",
        "__enter__",
        "__exit__",
    )
)


class NativeMeter:
    """One observer lifetime, with independent non-overlapping action windows."""

    def __init__(self, driver, *, root=None, statements_module=None):
        self._driver = driver
        self._root = None if root is None else Path(root).resolve()
        self._statements_module = statements_module
        self._thread = None
        self._enabled = self._started = False
        self._active = None
        self._lock = RLock()
        self._live = set()
        self._known = set()
        self._totals = Counter()
        self._errors = Counter()
        self.windows = []

    def _failure(self, component, error_type):
        # Fixed component labels and exception class names only; no exception text.
        with self._lock:
            key = (component, error_type)
            if key not in self._errors and len(self._errors) >= 16:
                key = ("additional_observer_failures", "suppressed")
            self._errors[key] += 1
            if self._active is not None:
                self._active["observer_errors"] += 1

    def _observe(self, component, action):
        try:
            action()
        except BaseException as error:
            self._failure(component, type(error).__name__)

    def _increment(self, key):
        with self._lock:
            self._totals[key] += 1
            if self._active is not None:
                self._active[key] = self._active.get(key, 0) + 1

    def _opened(self, connection):
        with self._lock:
            identity = id(connection)
            self._increment("connections_opened")
            if identity in self._live:
                self._failure("duplicate_live_handle", "IncompleteMeasurement")
            if identity not in self._known and len(self._known) >= 4096:
                self._failure("handle_tracking_capacity", "IncompleteMeasurement")
                return
            self._live.add(identity)
            self._known.add(identity)
            live = len(self._live)
            self._totals["connections_live_peak"] = max(self._totals["connections_live_peak"], live)
            if self._active is not None:
                self._active["connections_live_peak"] = max(
                    self._active["connections_live_peak"], live
                )

    def _closed(self, connection):
        with self._lock:
            identity = id(connection)
            if identity not in self._live:
                self._failure("untracked_successful_close", "IncompleteMeasurement")
                return
            self._live.remove(identity)
            self._increment("connections_closed")

    def _profile_event(self, _frame, event, function):
        if event not in {"c_call", "c_return", "c_exception"}:
            return
        receiver = getattr(function, "__self__", None)
        if type(receiver) is self._driver.Connection:
            kind = "Connection"
            connection = receiver
        elif type(receiver) is self._driver.Cursor:
            # Native cursor.close may retire its connection reference. Cursor
            # outcomes do not affect handle lifetime; inspect only before calls.
            if event != "c_call":
                return
            kind = "Cursor"
            connection = receiver.connection
        else:
            return
        if event == "c_call" and get_ident() != self._thread:
            self._failure("foreign_thread_native_use", "IncompleteMeasurement")
        method = getattr(function, "__name__", "")
        label = kind + "." + (method if method in _METHODS else "other")
        with self._lock:
            if id(connection) not in self._known:
                self._failure("handle_predates_observer", "IncompleteMeasurement")
            if event == "c_call" and self._active is not None:
                self._active["driver_calls"][label] += 1
            if kind == "Connection" and method == "close":
                if event == "c_return":
                    self._closed(connection)
                elif event == "c_exception":
                    self._increment("connection_close_failures")

    def _profile(self, frame, event, function):
        # A profile callback exception would silently disable CPython profiling.
        if event not in {"c_call", "c_return", "c_exception"}:
            return
        self._observe("native_profile", lambda: self._profile_event(frame, event, function))

    def _statement(self, statement):
        with self._lock:
            if self._active is None:
                return
            first = statement.lstrip().split(None, 1)
            word = first[0].upper() if first else ""
            self._active["statements"][word if word in _COMMANDS else "OTHER"] += 1
            if word not in {"SELECT", "WITH"} or self._root is None:
                return
            frame = sys._getframe(1)
            while frame is not None:
                try:
                    relative = Path(frame.f_code.co_filename).relative_to(self._root)
                except ValueError:
                    relative = None
                if (
                    relative is not None
                    and relative.parts[0] == "branespace"
                    and relative.name != "statements.py"
                ):
                    label = relative.as_posix() + ":" + frame.f_code.co_name
                    sites = self._active["read_sites"]
                    if label not in sites and len(sites) >= 256:
                        self._failure("read_site_capacity", "IncompleteMeasurement")
                        return
                    sites[label] += 1
                    return
                frame = frame.f_back

    @contextmanager
    def enabled(self):
        if self._started:
            raise NativeMeasurementError("A native meter has one observation lifetime.")
        if sys.getprofile() is not None or threading.getprofile() is not None:
            raise NativeMeasurementError("An existing profiler owns an execution thread.")
        # Python exposes only the current thread's installed profile function.
        # Refusing preexisting peers avoids replacing an unknowable per-thread
        # profiler. New peers inherit our observer, which rejects native use.
        if any(thread.ident != get_ident() for thread in threading.enumerate()):
            raise NativeMeasurementError("Enable native observation before starting other threads.")
        if getattr(self._driver, "pooling", False):
            raise NativeMeasurementError("Disable native driver pooling before fixture creation.")
        self._started = self._enabled = True
        self._thread = get_ident()
        connect = self._driver.connect
        primary = None
        armed = False

        def observed_connect(*args, **kwargs):
            if get_ident() != self._thread:
                self._failure("foreign_thread_connect", "IncompleteMeasurement")
            self._observe("connect_attempt", lambda: self._increment("connection_attempts"))
            try:
                connection = connect(*args, **kwargs)
            except BaseException:
                self._observe("connect_failure", lambda: self._increment("connection_failures"))
                raise
            self._observe("connect_success", lambda: self._opened(connection))
            return connection

        try:
            with ExitStack() as stack:
                stack.enter_context(patch.object(self._driver, "connect", observed_connect))
                if self._statements_module is not None:
                    execute = self._statements_module._execute

                    def observed_execute(connection, cursor, statement, parameters):
                        if get_ident() != self._thread:
                            self._failure("foreign_thread_statement", "IncompleteMeasurement")
                        self._observe("statement", lambda: self._statement(statement))
                        return execute(connection, cursor, statement, parameters)

                    stack.enter_context(
                        patch.object(self._statements_module, "_execute", observed_execute)
                    )
                threading.setprofile_all_threads(self._profile)
                armed = True
                try:
                    yield self
                finally:
                    if sys.getprofile() != self._profile or threading.getprofile() != self._profile:
                        self._failure("profile_replaced", "IncompleteMeasurement")
                    threading.setprofile_all_threads(None)
        except BaseException as error:
            if not armed:
                self._failure("observer_setup", type(error).__name__)
            primary = error
            raise
        finally:
            self._enabled = False
            if self._errors:
                message = "Native measurement is incomplete; inspect observer_errors."
                if primary is not None:
                    primary.add_note(message)
                else:
                    raise NativeMeasurementError(message)

    @contextmanager
    def measure(self, name):
        if not self._enabled or get_ident() != self._thread or self._active is not None:
            raise NativeMeasurementError("A native window requires its idle observation thread.")
        if type(name) is not str or re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", name) is None:
            raise ValueError("Use a bounded static measurement label.")
        if len(self.windows) >= 256:
            self._failure("window_capacity", "IncompleteMeasurement")
            raise NativeMeasurementError("Native measurement exceeded its window capacity.")
        window = dict(
            name=name,
            statements=Counter(),
            read_sites=Counter(),
            driver_calls=Counter(),
            connections_opened=0,
            connections_closed=0,
            connection_attempts=0,
            connection_failures=0,
            connection_close_failures=0,
            connections_live_at_start=len(self._live),
            connections_live_peak=len(self._live),
            observer_errors=0,
            error_type=None,
        )
        self._active = window
        started, cpu = time.monotonic(), time.process_time()
        try:
            yield window
        except BaseException as error:
            window["error_type"] = type(error).__name__
            raise
        finally:
            window["elapsed_seconds"] = time.monotonic() - started
            window["process_cpu_seconds"] = time.process_time() - cpu
            window["connections_live_at_end"] = len(self._live)
            self._active = None
            self.windows.append(window)

    def report(self):
        """Return only bounded metadata; the caller decides where to save it."""
        with self._lock:
            return {
                "valid": self._started and not self._enabled and not self._errors,
                "scope": "native handles opened while enabled; one execution thread",
                "windows": [
                    {
                        key: dict(value) if isinstance(value, Counter) else value
                        for key, value in window.items()
                    }
                    for window in self.windows
                ],
                "lifecycle": dict(self._totals) | {"connections_live": len(self._live)},
                "observer_errors": [
                    {"component": component, "error_type": error_type, "count": count}
                    for (component, error_type), count in self._errors.items()
                ],
                "unavailable_metrics": [
                    "wire round trips and server-side procedure work",
                    "rows, bytes, memory and lease wait/acquisition accounting",
                    "SQL fingerprints and commands outside optional adapter _execute hook",
                    "multi-thread workflow attribution; foreign native use invalidates this run",
                ],
            }
