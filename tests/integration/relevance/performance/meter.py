"""Content-free SQLite observation installed before providers create connections.

``enabled()`` patches sqlite3's two connect entry points for this process. Use it
only in an isolated, serial test. ``measure()`` selects independent windows;
connections retained from setup consult the current window at callback time.

Statements are SQLite trace callbacks, not round trips or physical reads. WITH
is classified as a read for continuity with the existing baseline, even though
SQLite also permits WITH-prefixed mutations. Trigger callbacks can repeat the
outer statement. Only closed categories and repository read callsites survive;
SQL text, bind values, connection destinations and exception messages do not.

VM work is progress-callback count times the configured interval, an approximation
including SQLite preparation/execution work, not an exact instruction total.
Process CPU and elapsed time include instrumentation and all concurrent process
work. Rows/bytes read and disk I/O are unavailable, not zero. Native C-call
profiling observes acknowledged explicit closes without wrapping/subclassing
connections. Open handles are retained until close/disarm, so the disposable
fixture must explicitly close them; implicit GC closure is outside this meter's
scope. A nonzero final live count cannot prove fixture cleanup. Retained handles
are disarmed, not closed, when the meter exits.

Replacing trace/progress handlers, using a custom connection factory, or native
use of a handle whose open was not observed marks the measurement invalid.
Closed objects are retained until disarm to distinguish idempotent closes from
unobserved connections without object-ID reuse. Install before any fixture threads and without another
profiler; new fixture threads inherit observation. Callback failures are latched
because sqlite3 swallows trace exceptions. A primary operation exception is
preserved; it receives a safe note.
"""

import re
import sqlite3
import sys
import threading
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from unittest.mock import patch

_CATEGORIES = frozenset(
    [
        "SELECT",
        "WITH",
        "INSERT",
        "UPDATE",
        "DELETE",
        "REPLACE",
        "CREATE",
        "DROP",
        "ALTER",
        "PRAGMA",
        "BEGIN",
        "COMMIT",
        "END",
        "ROLLBACK",
        "SAVEPOINT",
        "RELEASE",
        "REINDEX",
        "ANALYZE",
        "VACUUM",
        "ATTACH",
        "DETACH",
        "EXPLAIN",
    ]
)
_LABEL = re.compile(r"[a-z][a-z0-9_.-]{0,63}\Z")


class InstrumentationError(RuntimeError):
    """A measurement is incomplete; never treat its counts as valid evidence."""


def _error_type(error):
    kind = type(error)
    return kind.__name__ if kind.__module__ in {"builtins", "sqlite3"} else "application_exception"


def _category(statement):
    remaining = statement.lstrip()
    while remaining.startswith(("--", "/*")):
        if remaining.startswith("--"):
            _, separator, remaining = remaining.partition("\n")
        else:
            _, separator, remaining = remaining.partition("*/")
        if not separator:
            return "OTHER"
        remaining = remaining.lstrip()
    match = re.match(r"[A-Za-z]+", remaining)
    word = match.group().upper() if match else "OTHER"
    return word if word in _CATEGORIES else "OTHER"


class SQLiteMeter:
    def __init__(self, *, root=None, progress_interval=100):
        if type(progress_interval) is not int or progress_interval < 1:
            raise ValueError("progress_interval must be a positive integer")
        self.root = Path(root or Path(__file__).resolve().parents[4]).resolve()
        self.progress_interval = progress_interval
        self.windows = []
        self._active = None
        self._enabled = False
        self._used = False
        self._lock = RLock()
        self._connections = {}
        self._closed_connections = {}
        self._lifecycle = Counter(
            dict.fromkeys(
                (
                    "open_attempts",
                    "opened",
                    "open_failures",
                    "close_attempts",
                    "closed",
                    "close_failures",
                ),
                0,
            )
        )
        self._live_peak = 0
        self._errors = Counter()
        self._profile_callback = self._profile
        self._native_connect = None
        self._live_at_exit = None

    @property
    def active_window_name(self):
        """A content-free join key for a separate logical-boundary observer."""
        with self._lock:
            return None if self._active is None else self._active["name"]

    def _fail(self, code):
        with self._lock:
            self._errors[code] += 1
            if self._active is not None:
                self._active["observer_errors"][code] += 1

    def _connection_event(self, name):
        with self._lock:
            self._lifecycle[name] += 1
            if self._active is not None:
                self._active["connections_" + name] += 1

    def _opened_connection(self, connection):
        with self._lock:
            key = id(connection)

            self._connections[key] = dict(
                connection=connection, trace_owned=False, progress_owned=False
            )
            self._connection_event("opened")
            live = len(self._connections)
            self._live_peak = max(self._live_peak, live)
            if self._active is not None:
                self._active["connections_live_peak"] = max(
                    self._active["connections_live_peak"], live
                )

    def _closed_connection(self, connection):
        with self._lock:
            if self._connections.pop(id(connection), None) is None:
                self._fail("close_without_open")
            self._closed_connections[id(connection)] = connection
            self._connection_event("closed")

    def _record_native(self, frame, event, operation):
        if not event.startswith("c_"):
            return
        name = getattr(operation, "__name__", None)
        if (
            event == "c_call"
            and operation is self._native_connect
            and frame.f_code is not self._connect.__func__.__code__
        ):
            self._fail("unobserved_connect_entry")
            return
        if name == "setprofile" and event == "c_call":
            self._fail("native_profile_replaced")
            return
        owner = getattr(operation, "__self__", None)
        if not isinstance(owner, (sqlite3.Connection, sqlite3.Cursor)):
            return
        if isinstance(owner, sqlite3.Cursor):
            # Cursor.connection is only inspected before the native operation.
            if event != "c_call":
                return
            connection = owner.connection
        else:
            connection = owner
        with self._lock:
            state = self._connections.get(id(connection))
            if state is None:
                if event == "c_call" and id(connection) not in self._closed_connections:
                    self._fail("unobserved_connection_used")
                return
            if name == "close" and isinstance(owner, sqlite3.Connection):
                if event == "c_call":
                    self._connection_event("close_attempts")
                elif event == "c_return":
                    self._closed_connection(connection)
                elif event == "c_exception":
                    self._connection_event("close_failures")
            elif (
                name in {"set_trace_callback", "set_progress_handler"}
                and event == "c_call"
                and frame.f_code is not self._attach.__func__.__code__
            ):
                kind = "trace" if name == "set_trace_callback" else "progress"
                state[kind + "_owned"] = False
                self._fail(kind + "_callback_replaced")

    def _profile(self, frame, event, operation):
        if not self._enabled:
            return
        try:
            self._record_native(frame, event, operation)
        except BaseException:
            self._fail("native_profile_failed")

    def _read_site(self):
        frame = sys._getframe(1)
        try:
            while frame is not None:
                try:
                    path = Path(frame.f_code.co_filename).relative_to(self.root)
                except ValueError:
                    path = None
                if (
                    path is not None
                    and path.parts
                    and path.parts[0] == "branespace"
                    and path.as_posix()
                    != "branespace/data_layer/common/transactions/connections/leased_handles.py"
                ):
                    return f"{path.as_posix()}:{frame.f_code.co_name}:{frame.f_lineno}"
                frame = frame.f_back
            return "outside_branespace"
        finally:
            del frame

    def _record_statement(self, statement):
        category = _category(statement)
        site = self._read_site() if category in {"SELECT", "WITH"} else None
        with self._lock:
            if not self._enabled or self._active is None:
                return
            self._active["statements"][category] += 1
            if site is not None:
                self._active["read_sites"][site] += 1

    def _trace(self, statement):
        if not self._enabled or self._active is None:
            return
        try:
            self._record_statement(statement)
        except BaseException:
            self._fail("trace_callback_failed")

    def _record_progress(self):
        with self._lock:
            if self._enabled and self._active is not None:
                self._active["vm_progress_callbacks"] += 1

    def _progress(self):
        try:
            self._record_progress()
        except BaseException:
            self._fail("progress_callback_failed")
        return 0

    def _connect(self, native, *args, **kwargs):
        # Python 3.14 still permits the deprecated positional factory argument.
        if len(args) > 5 or kwargs.get("factory", sqlite3.Connection) is not sqlite3.Connection:
            self._fail("unsupported_connection_factory")
            raise InstrumentationError("SQLite meter requires the default connection factory")
        self._connection_event("open_attempts")
        try:
            connection = native(*args, **kwargs)
        except BaseException:
            self._connection_event("open_failures")
            raise
        try:
            self._opened_connection(connection)
            self._attach(connection)
        except BaseException:
            self._fail("observer_install_failed")
            connection.close()
            raise InstrumentationError("SQLite observer installation failed") from None
        return connection

    def _attach(self, connection):
        state = self._connections[id(connection)]
        connection.set_trace_callback(self._trace)
        state["trace_owned"] = True
        connection.set_progress_handler(self._progress, self.progress_interval)
        state["progress_owned"] = True

    def _check(self, primary):
        if self._enabled and (
            sys.getprofile() is not self._profile_callback
            or threading.getprofile() is not self._profile_callback
        ):
            self._fail("native_profile_lost")
        if self._errors:
            if primary is not None:
                primary.add_note("SQLite measurement is invalid; inspect observer_errors")
            else:
                raise InstrumentationError("SQLite measurement is invalid; inspect observer_errors")

    def _detach_callbacks(self, state):
        if state["trace_owned"]:
            state["connection"].set_trace_callback(None)
        if state["progress_owned"]:
            state["connection"].set_progress_handler(None, 0)

    def _disarm(self):
        for state in tuple(self._connections.values()):
            try:
                self._detach_callbacks(state)
            except BaseException:
                self._fail("observer_disarm_failed")
        self._live_at_exit = len(self._connections)
        self._connections.clear()
        self._closed_connections.clear()

    @contextmanager
    def enabled(self):
        if self._used or getattr(sqlite3.connect, "_workflow_meter", False):
            raise InstrumentationError("SQLite meter cannot be reused or nested")
        if sys.getprofile() is not None or threading.getprofile() is not None:
            raise InstrumentationError("SQLite meter requires exclusive native profiling")
        if len(threading.enumerate()) != 1:
            raise InstrumentationError("Install SQLite meter before starting fixture threads")
        self._used = True
        native = sqlite3.connect
        self._native_connect = native

        def connect(*args, **kwargs):
            return self._connect(native, *args, **kwargs)

        connect._workflow_meter = True
        primary = None
        threading.setprofile_all_threads(self._profile_callback)
        self._enabled = True
        try:
            with (
                patch.object(sqlite3, "connect", connect),
                patch.object(sqlite3.dbapi2, "connect", connect),
            ):
                yield self
        except BaseException as error:
            primary = error
            raise
        finally:
            if (
                sys.getprofile() is not self._profile_callback
                or threading.getprofile() is not self._profile_callback
            ):
                self._fail("native_profile_lost")
            self._enabled = False
            threading.setprofile_all_threads(None)
            self._disarm()
            self._check(primary)

    @contextmanager
    def measure(self, name):
        if not isinstance(name, str) or _LABEL.fullmatch(name) is None:
            raise ValueError("Measurement names must be fixed short diagnostic labels")
        with self._lock:
            if not self._enabled or self._active is not None:
                raise InstrumentationError("Measurement requires one active SQLite meter")
            live = len(self._connections)
            record = dict(
                name=name,
                statements=Counter(),
                read_sites=Counter(),
                observer_errors=Counter(),
                connections_open_attempts=0,
                connections_opened=0,
                connections_open_failures=0,
                connections_close_attempts=0,
                connections_closed=0,
                connections_close_failures=0,
                connections_live_at_start=live,
                connections_live_peak=live,
                vm_progress_callbacks=0,
                error_type=None,
            )
            self._active = record
        started, cpu = time.perf_counter(), time.process_time()
        primary = None
        try:
            yield record
        except BaseException as error:
            primary = error
            record["error_type"] = _error_type(error)
            raise
        finally:
            with self._lock:
                record["elapsed_seconds"] = time.perf_counter() - started
                record["process_cpu_seconds"] = time.process_time() - cpu
                record["connections_live_at_end"] = len(self._connections)
                record["vm_steps_approx"] = record["vm_progress_callbacks"] * self.progress_interval
                self._active = None
                self.windows.append(record)
            self._check(primary)

    def report(self):
        with self._lock:
            windows = [
                {
                    key: dict(value) if isinstance(value, Counter) else value
                    for key, value in row.items()
                }
                for row in self.windows
            ]
            return dict(
                schema_version=1,
                engine="sqlite",
                valid=not self._errors,
                windows=windows,
                lifecycle={
                    **dict(self._lifecycle),
                    "live": len(self._connections) if self._enabled else self._live_at_exit,
                    "live_peak": self._live_peak,
                },
                observer_errors=dict(self._errors),
                vm_progress_interval=self.progress_interval,
                unavailable_metrics=["rows_read", "bytes_read", "physical_disk_io"],
            )


def measure_vm_steps(connection, operation):
    """Count SQLite VM progress callbacks during one operation on an existing connection."""
    steps = 0

    def progress():
        nonlocal steps
        steps += 1
        return 0

    connection.set_progress_handler(progress, 1)
    try:
        result = operation()
    finally:
        connection.set_progress_handler(None, 0)
    return result, steps
