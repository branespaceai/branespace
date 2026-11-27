"""R&D-only whole-turn SQLite acquisition fence; no product authority is supplied.

Install before fixture setup, in an isolated serial process. The selected-provider
R&D audit hook rejects unowned borrows before native entry. Native-call profiling
also catches direct handles and extra snapshots on the same borrower. Diagnostics
contain callsites and equality ordinals, never SQL, parameters, paths or payloads.
Observation mode inventories existing violations; strict mode raises on the first.
Both modes retain violations outside application exception handling.
"""

import ast
import os
import sqlite3
import sys
import threading
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote, urlsplit

from branespace.data_layer.common.transactions.connections import leased_handles

from .native_calls import NativeCallMeter, sql_shape, statement_kind

_FLAG = "BRANESPACE_RND_SQLITE_ACQUISITIONS"
_ACTIVE = None
_HOOK_INSTALLED = False


class AcquisitionFenceViolation(AssertionError):
    pass


def _path(value):
    value = os.fspath(value)
    if value.startswith("file:"):
        value = unquote(urlsplit(value).path)
    return value if value == ":memory:" else str(Path(value).expanduser().resolve())


def _audit(event, arguments):
    if _ACTIVE is not None:
        if event == "branespace.sqlite.acquire":
            _ACTIVE.audit_acquisition(*arguments)
        elif event == "sqlite3.connect":
            _ACTIVE.audit_connect(arguments[0])
        elif event == "sqlite3.connect/handle":
            _ACTIVE.audit_handle(arguments[0])


class AcquisitionFence(NativeCallMeter):
    """Test policy and counters; operation labels cannot authorize acquisitions."""

    def __init__(self, *, root=None, strict=False, budget_rows=("worker.admission",)):
        super().__init__(root=root)
        self.strict = strict
        self.acquisitions, self.operations, self.violations, self.cuts = [], [], [], []
        self._selected = None
        self._turn_active = False
        self._operation = ContextVar("measured_storage_operation", default=None)
        self._acquisition = ContextVar("measured_storage_acquisition", default=None)
        self._actor = ContextVar("measured_storage_actor", default="turn")
        self._paths, self._opening_paths, self._ast = {}, {}, {}
        self._direct_handles = {}
        self._transport_codes = ()
        self._violation_keys = set()
        self._owners = {}
        self._budget_rows = frozenset(budget_rows)

    def _stack(self):
        return self._sites(sys._getframe(2))

    @staticmethod
    def _site_owner(sites):
        # Diagnostics attribute the actual consumer even when it has no budget
        # permission. These names never mint a permit or exempt a borrow.
        for prefix in ("branespace/app/", "branespace/kernel/", "branespace/data_layer/"):
            for site in sites:
                if site.startswith(prefix):
                    parts = site.split(":")
                    return parts[0] + ":" + parts[-1]
        for site in sites:
            if site.startswith("tests/") and "/costs/acquisition_fence.py:" not in site:
                parts = site.split(":")
                return parts[0] + ":" + parts[-1]
        return None

    def _violate(self, code, *, acquisition=None, call=None, sites=None):
        sites = self._stack() if sites is None else sites
        key = code, acquisition, call
        with self._lock:
            if key not in self._violation_keys:
                self._violation_keys.add(key)
                self.violations.append(
                    dict(code=code, acquisition=acquisition, call=call, sites=sites)
                )
        if self.strict:
            raise AcquisitionFenceViolation(self.failure_message())

    def failure_message(self):
        counts = dict(Counter(row["code"] for row in self.violations))
        first = self.violations[0] if self.violations else {}
        return (
            f"SQLite acquisition fence: {counts}; first offending stack: {first.get('sites', [])}"
        )

    @contextmanager
    def actor(self, name):
        """Explicit independent test actor, e.g. the real revocation command.

        Its work is measured and separately reported; it cannot consume or lend
        the Run's operation allowance. The scenario runner owns these labels.
        """
        if name == "turn" or not name:
            raise ValueError("Independent actors need a distinct fixed name")
        token = self._actor.set(name)
        try:
            yield
        finally:
            self._actor.reset(token)

    @contextmanager
    def operation(self, name, *, owner, provider, budget_row=None):
        if not self._turn_active:
            yield
            return
        actor = self._actor.get()
        selected = getattr(provider, "connection_owner", None)
        with self._lock:
            row = dict(
                id=len(self.operations) + 1,
                name=name,
                budget_row=budget_row,
                actor=actor,
                acquisitions=[],
                cuts=[],
                outcome="open",
            )
            self.operations.append(row)
            # Keep identity references only while running, never in the report.
            self._owners[row["id"]] = (owner, provider, selected)
        token = self._operation.set(row)
        try:
            with self.phase(name):
                yield
        except BaseException:
            row["outcome"] = "raised"
            raise
        else:
            row["outcome"] = "returned"
        finally:
            self._operation.reset(token)

    def _new_acquisition(
        self, *, path, readonly=None, confirmation=None, source="managed", sites=None
    ):
        operation = self._operation.get()
        sites = self._stack() if sites is None else sites
        with self._lock:
            row = dict(
                id=len(self.acquisitions) + 1,
                operation=None if operation is None else operation["id"],
                owner=self._site_owner(sites),
                actor=self._actor.get(),
                readonly=readonly,
                confirmation=confirmation,
                sites=sites,
                cuts=[],
                audit_seen=False,
                outcome="open",
                source=source,
                selected_database=path == self._selected,
            )
            self.acquisitions.append(row)
            if operation is not None:
                operation["acquisitions"].append(row["id"])
        return row

    def audit_connect(self, path):
        path = _path(path)
        frame = sys._getframe(1)
        managed = False
        while frame is not None:
            if frame.f_code in self._transport_codes:
                managed = True
                break
            frame = frame.f_back
        row = None
        if self._turn_active and not managed:
            row = self._new_acquisition(path=path, source="native")
            if row["actor"] == "turn":
                self._violate("unmanaged_acquisition", acquisition=row["id"], sites=row["sites"])
        self._opening_paths[threading.get_ident()] = path, managed, row

    def audit_handle(self, connection):
        path, managed, row = self._opening_paths.pop(threading.get_ident())
        self._paths[id(connection)] = path
        if not managed:
            self._direct_handles[id(connection)] = row

    @contextmanager
    def _borrow(self, *, path, readonly, confirmation):
        if not self._turn_active:
            yield
            return
        row = self._new_acquisition(path=_path(path), readonly=readonly, confirmation=confirmation)
        token = self._acquisition.set(row)
        try:
            # The product's default-off audit hook calls audit_acquisition before
            # the real borrower opens. Merely wrapping a method grants nothing.
            yield
            row["outcome"] = "returned"
        except BaseException:
            row["outcome"] = "raised"
            raise
        finally:
            self._acquisition.reset(token)
            if not row["audit_seen"]:
                self._violate("missing_provider_hook", acquisition=row["id"], sites=row["sites"])

    def audit_acquisition(self, path, readonly, confirmation):
        if not self._turn_active:
            return
        row, operation = self._acquisition.get(), self._operation.get()
        if row is None or row["audit_seen"]:
            self._violate("unobserved_borrow", sites=self._stack())
            return
        row["audit_seen"] = True
        if row["actor"] != "turn":
            return
        if _path(path) != self._selected:
            self._violate("foreign_database_acquisition", acquisition=row["id"], sites=row["sites"])
        if operation is None or operation["budget_row"] not in self._budget_rows:
            self._violate("unbudgeted_acquisition", acquisition=row["id"], sites=row["sites"])
        elif len(operation["acquisitions"]) > 1:
            self._violate("extra_acquisition", acquisition=row["id"], sites=row["sites"])
        else:
            caller = sys._getframe(2)
            acquired_owner = caller.f_locals.get("self")
            expected_owner = self._owners[operation["id"]][2]
            if acquired_owner is not expected_owner or expected_owner is None:
                self._violate(
                    "foreign_acquisition_owner", acquisition=row["id"], sites=row["sites"]
                )
            prior = [
                value
                for value in self.operations
                if value["actor"] == "turn"
                and value["budget_row"] == operation["budget_row"]
                and value["acquisitions"]
            ]
            if len(prior) > 1:
                self._violate("repeated_budget_row", acquisition=row["id"], sites=row["sites"])
        if (readonly, confirmation) != (row["readonly"], row["confirmation"]):
            self._violate("acquisition_profile_changed", acquisition=row["id"], sites=row["sites"])

    def _sql(self, frame, method):
        # This is inert AST inspection of the Python call expression. It never
        # evaluates calls, reads bind parameters, or records expanded SQL.
        if frame.f_globals is vars(leased_handles):
            args = frame.f_locals.get("args", ())
            return args[0] if args else frame.f_locals.get("kwargs", {}).get("sql")
        path = Path(frame.f_code.co_filename)
        if not path.is_relative_to(self.root):
            raise ValueError("Native SQL has no inspected repository callsite")
        if path not in self._ast:
            self._ast[path] = tuple(
                node
                for node in ast.walk(ast.parse(path.read_text()))
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            )
        candidates = [
            node
            for node in self._ast[path]
            if node.func.attr == method and node.lineno <= frame.f_lineno <= node.end_lineno
        ]
        node = min(
            candidates,
            key=lambda item: (item.end_lineno - item.lineno, item.end_col_offset - item.col_offset),
        )

        def scalar(value):
            if isinstance(value, ast.Constant):
                return value.value
            if isinstance(value, ast.Name):
                return frame.f_locals.get(value.id, frame.f_globals.get(value.id))
            if isinstance(value, ast.JoinedStr):
                return "".join(
                    str(scalar(item.value))
                    if isinstance(item, ast.FormattedValue)
                    else str(scalar(item))
                    for item in value.values
                )
            if isinstance(value, ast.IfExp):
                condition = scalar(value.test)
                if type(condition) is not bool:
                    raise ValueError("SQL condition is not a boolean")
                return scalar(value.body if condition else value.orelse)
            raise ValueError("Uninspected SQL expression")

        return scalar(node.args[0])

    def _record_native(self, frame, event, operation):
        super()._record_native(frame, event, operation)
        if not self._turn_active or not event.startswith("c_"):
            return
        native = getattr(operation, "__self__", None)
        method = getattr(operation, "__name__", None)
        if not isinstance(native, (sqlite3.Connection, sqlite3.Cursor)):
            return
        connection = native.connection if isinstance(native, sqlite3.Cursor) else native
        direct = self._direct_handles.get(id(connection))
        if method == "close" and event == "c_return" and direct is not None:
            direct["outcome"] = "closed"
        if event != "c_call" or method not in {"execute", "executemany", "executescript"}:
            return
        call = self.calls[-1]
        row = self._acquisition.get()
        if id(connection) in self._direct_handles:
            if direct is None:
                direct = self._new_acquisition(
                    path=self._paths.get(id(connection)), source="native", sites=call["sites"]
                )
                self._direct_handles[id(connection)] = direct
                if direct["actor"] == "turn":
                    self._violate(
                        "unmanaged_acquisition", acquisition=direct["id"], sites=call["sites"]
                    )
            row = direct
        call["acquisition"] = None if row is None else row["id"]
        call["actor"] = self._actor.get()
        if row is None:
            self._violate("native_without_acquisition", call=call["id"], sites=call["sites"])
        elif row["actor"] != call["actor"]:
            self._violate(
                "acquisition_actor_changed",
                acquisition=row["id"],
                call=call["id"],
                sites=call["sites"],
            )
        try:
            sql = self._sql(frame, method)
            if type(sql) is not str:
                raise ValueError("Native SQL expression is not text")
            kind = statement_kind(sql_shape(sql))
        except Exception:
            self._violate("unclassified_native_call", call=call["id"], sites=call["sites"])
            return
        if method == "executescript":
            self._violate("unbounded_script", call=call["id"], sites=call["sites"])
            return
        if method == "executemany" and not connection.in_transaction:
            self._violate("autocommit_batch", call=call["id"], sites=call["sites"])
        if connection.in_transaction or kind not in {
            "BEGIN",
            "SAVEPOINT",
            "SELECT",
            "INSERT",
            "UPDATE",
            "DELETE",
            "REPLACE",
        }:
            return
        with self._lock:
            cut = dict(
                id=len(self.cuts) + 1,
                acquisition=None if row is None else row["id"],
                call=call["id"],
                kind="transaction" if kind in {"BEGIN", "SAVEPOINT"} else "autocommit_statement",
                actor=self._actor.get(),
                sites=call["sites"],
            )
            self.cuts.append(cut)
            if row is not None:
                row["cuts"].append(cut["id"])
                if row["operation"] is not None:
                    self.operations[row["operation"] - 1]["cuts"].append(cut["id"])
                if row["actor"] == "turn" and len(row["cuts"]) > 1:
                    self._violate(
                        "extra_snapshot",
                        acquisition=row["id"],
                        call=call["id"],
                        sites=call["sites"],
                    )

    def _profile(self, frame, event, operation):
        if self._enabled:
            try:
                with self._lock:
                    self._record_native(frame, event, operation)
            except AcquisitionFenceViolation:
                # CPython removes a profiling function that raises. This failed
                # strict run is deliberately incomplete; its violation survives.
                raise
            except BaseException:
                self._fail("native_profile_failed")

    @contextmanager
    def enabled(self):
        global _ACTIVE, _HOOK_INSTALLED
        if _ACTIVE is not None:
            raise ValueError("Acquisition observers cannot overlap")
        if not _HOOK_INSTALLED:
            sys.addaudithook(_audit)
            _HOOK_INSTALLED = True
        from branespace.data_layer.sqlite.transactions import resources

        pooled, ordinary = (
            resources.SQLiteConnectionOwner._connection,
            resources.ordinary_connection,
        )
        # These exact native opener frames identify transport creation, not
        # permission. Every borrower still needs its separate operation permit.
        self._transport_codes = (
            resources.SQLiteConnectionOwner._open.__wrapped__.__code__,
            ordinary.__wrapped__.__code__,
        )

        @contextmanager
        def connection(owner, **values):
            with (
                self._borrow(
                    path=owner._path,
                    readonly=values.get("readonly", False),
                    confirmation=values.get("confirmation", False),
                ),
                pooled(owner, **values) as result,
            ):
                yield result

        @contextmanager
        def standalone(path, *, owner=None, **values):
            if owner is not None:
                with ordinary(path, owner=owner, **values) as result:
                    yield result
            else:
                with (
                    self._borrow(
                        path=path,
                        readonly=values.get("readonly", False),
                        confirmation=values.get("confirmation", False),
                    ),
                    ordinary(path, **values) as result,
                ):
                    yield result

        _ACTIVE = self
        try:
            with (
                super().enabled(),
                patch.dict(os.environ, {_FLAG: "1"}),
                patch.object(resources.SQLiteConnectionOwner, "_connection", connection),
                patch.object(resources, "ordinary_connection", standalone),
            ):
                yield self
        finally:
            _ACTIVE = None

    @contextmanager
    def turn(self, provider):
        if self._turn_active:
            raise ValueError("Measured turns cannot overlap")
        self._selected = _path(provider.path)
        with self.measure("action.memory_turn"):
            self._turn_active = True
            try:
                yield
            finally:
                self._turn_active = False
                if self.strict and self.violations:
                    raise AcquisitionFenceViolation(self.failure_message())

    def acquisition_report(self):
        acquisitions = [r for r in self.acquisitions if r["actor"] == "turn"]
        return dict(
            acquisitions=self.acquisitions,
            operations=self.operations,
            cuts=self.cuts,
            violations=self.violations,
            counts=dict(
                acquisitions=len(acquisitions),
                database_units=sum(max(1, len(r["cuts"])) for r in acquisitions),
                cuts=sum(c["actor"] == "turn" for c in self.cuts),
                unattributed=sum(r["owner"] is None for r in acquisitions),
                unbudgeted=sum(
                    r["source"] != "managed"
                    or r["operation"] is None
                    or self.operations[r["operation"] - 1]["budget_row"] not in self._budget_rows
                    for r in acquisitions
                ),
                executes=sum(c["method"] == "execute" for c in self.calls),
                batches=sum(c["method"] == "executemany" for c in self.calls),
            ),
            by_owner=dict(Counter(r["owner"] for r in acquisitions)),
            observer_errors=dict(self._errors),
        )
