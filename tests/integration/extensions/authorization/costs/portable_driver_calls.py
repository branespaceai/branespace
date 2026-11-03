"""Value-free Python driver-entry counts for focused selected-storage scenarios.

This observer never wraps or replaces a connection, cursor or driver method.
It records Python/C driver method entry, including failures. Driver-internal
delegation remains visible but is excluded from external-entry totals: e.g.
psycopg Connection.execute -> Cursor.execute is one application entry. A new
application call from a native callback is a separate entry. These are Python
method counts, not wire round trips, table accesses or transaction counts.

No SQL, parameters, result values, exception text or connection attributes are
read. SQL statement breakdown continues to belong to the existing SQLite meter.
"""

import importlib
import sys
import threading
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

_METHODS = frozenset(
    {
        "execute",
        "executemany",
        "executescript",
        "fetchone",
        "fetchmany",
        "fetchall",
        "commit",
        "rollback",
        "__enter__",
        "__exit__",
        "cursor",
        "close",
    }
)
_DRIVERS = {
    "sqlite": ("sqlite3", ("Connection", "Cursor")),
    "postgresql": ("psycopg", ("Connection", "Cursor", "ServerCursor")),
    "mysql": ("pymysql.connections", ("Connection",)),
    "oracle": ("oracledb", ("Connection", "Cursor")),
    "sqlserver": ("pyodbc", ("Connection", "Cursor")),
}


class PortableDriverCalls:
    def __init__(self, *, root):
        self.root = Path(root).resolve()
        self.calls, self.errors, self.drivers = [], Counter(), {}
        self._types, self._pending = {}, {}
        self._decorated = {}
        self._window = ContextVar("driver_call_window", default=None)
        self._phases = ContextVar("driver_call_phases", default=())
        self._fixture = ContextVar("driver_call_fixture", default=None)
        self._enabled = False
        self._callback = self._profile

    def _load_drivers(self):
        for engine, (module_name, names) in _DRIVERS.items():
            try:
                module = importlib.import_module(module_name)
            except ImportError:
                self.drivers[engine] = "unavailable"
                continue
            types = tuple(getattr(module, name) for name in names if hasattr(module, name))
            if engine == "mysql":
                cursors = importlib.import_module("pymysql.cursors")
                types += (cursors.Cursor,)
            self._types[engine] = types
            self.drivers[engine] = "observed_when_called"
            for cls in types:
                for name in _METHODS:
                    method = getattr(cls, name, None)
                    code = getattr(method, "__code__", None)
                    if code is None or code.co_name == name:
                        continue
                    # python-oracledb publishes sync_operation wrappers sharing
                    # one code object. Identify the known wrapped function;
                    # never inspect their *args/**kwargs or connection state.
                    closure = dict(zip(code.co_freevars, method.__closure__ or (), strict=True))
                    if "f" in closure:
                        self._decorated.setdefault(code, {})[id(closure["f"].cell_contents)] = name

    @contextmanager
    def enabled(self):
        if self._enabled or sys.getprofile() is not None or threading.getprofile() is not None:
            raise RuntimeError("Driver entry observer requires exclusive profiler custody.")
        self._load_drivers()
        self._enabled = True
        threading.setprofile_all_threads(self._callback)
        try:
            yield self
        finally:
            if (
                sys.getprofile() is not self._callback
                or threading.getprofile() is not self._callback
            ):
                self.errors["profiler_custody_lost"] += 1
            threading.setprofile_all_threads(None)
            self._enabled = False
            if any(self._pending.values()):
                self.errors["driver_call_stack_unclosed"] += 1
        if self.errors:
            raise RuntimeError("Driver entry observation is incomplete.")

    @contextmanager
    def measure(self, name):
        token = self._window.set(name)
        try:
            yield
        finally:
            self._window.reset(token)

    @contextmanager
    def phase(self, name):
        token = self._phases.set((*self._phases.get(), name))
        try:
            yield
        finally:
            self._phases.reset(token)

    @contextmanager
    def fixture(self, name):
        token = self._fixture.set(name)
        try:
            yield
        finally:
            self._fixture.reset(token)

    def _entry(self, frame, event, operation):
        if event.startswith("c_"):
            owner = getattr(operation, "__self__", None)
            method = getattr(operation, "__name__", None)
            key = ("c", id(owner), method)
            caller = frame
        elif event in {"call", "return"}:
            method = frame.f_code.co_name
            if method not in _METHODS:
                decorated = self._decorated.get(frame.f_code)
                if decorated is None:
                    return None
                method = decorated.get(id(frame.f_locals.get("f")))
                if method is None:
                    return None
            owner = frame.f_locals.get("self")
            key = ("python", id(frame))
            caller = frame.f_back
        else:
            return None
        if method not in _METHODS:
            return None
        engine = next(
            (name for name, types in self._types.items() if isinstance(owner, types)), None
        )
        if engine is None:
            return None
        module = "" if caller is None else caller.f_globals.get("__name__", "")
        internal = any(
            module == prefix or module.startswith(prefix + ".")
            for prefix in ("sqlite3", "psycopg", "pymysql", "oracledb", "pyodbc")
        )
        return key, engine, method, type(owner).__name__, caller, internal

    def _sites(self, frame):
        sites = []
        while frame is not None:
            path = Path(frame.f_code.co_filename)
            if path.is_relative_to(self.root):
                relative = path.relative_to(self.root)
                if relative.parts[0] in {"branespace", "tests"}:
                    sites.append(f"{relative}:{frame.f_lineno}:{frame.f_code.co_name}")
            frame = frame.f_back
        return sites

    def _profile(self, frame, event, operation):
        try:
            entry = self._entry(frame, event, operation)
            if entry is None:
                return
            key, engine, method, receiver, caller, internal = entry
            stack = self._pending.setdefault(threading.get_ident(), [])
            if event in {"call", "c_call"}:
                if self._window.get() is None:
                    return
                row = dict(
                    id=len(self.calls) + 1,
                    engine=engine,
                    method=method,
                    receiver=receiver,
                    window=self._window.get(),
                    phases=self._phases.get(),
                    fixture=self._fixture.get(),
                    driver_internal=internal,
                    parent=None if not stack else stack[-1][1]["id"],
                    outcome="open",
                    sites=self._sites(caller),
                )
                self.calls.append(row)
                stack.append((key, row))
            elif stack and stack[-1][0] == key:
                _, row = stack.pop()
                # sys.setprofile cannot distinguish Python exceptions from a
                # Python method returning None; entry counts include both.
                row["outcome"] = (
                    "raised"
                    if event == "c_exception"
                    else "returned"
                    if event == "c_return"
                    else "returned_or_raised"
                )
            elif any(pending == key for pending, _ in stack):
                self.errors["driver_call_stack_mismatch"] += 1
        except Exception:
            self.errors["observer_failure"] += 1

    def report(self):
        totals = {}
        for row in self.calls:
            key = row["window"]
            window = totals.setdefault(
                key,
                {
                    "product": Counter(),
                    "fixture": Counter(),
                    "driver_internal": Counter(),
                },
            )
            category = (
                "driver_internal"
                if row["driver_internal"]
                else "fixture"
                if row["fixture"] is not None
                else "product"
            )
            window[category][row["method"]] += 1
        return {
            "unit": "Python driver method entry",
            "valid": not self.errors,
            "observer_errors": dict(self.errors),
            "drivers": self.drivers,
            "windows": totals,
            "calls": self.calls,
        }
