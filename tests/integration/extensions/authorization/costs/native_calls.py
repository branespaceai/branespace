"""Count Python SQLite calls without changing native connection/cursor types.

Install before fixture setup, in an isolated process, then measure ``action.*``
windows. Trace callbacks describe calls; they never increment the call counter.
Only redacted SQL shapes, repository callsites and per-run equality ordinals are
retained. Shape equality can merge static literals, so it is not template identity.
The parent SQLiteMeter owns native-handle, callback and profile coverage checks.
"""

import hmac
import re
import secrets
import sqlite3
import threading
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar

from tests.integration.relevance.performance.meter import SQLiteMeter, _category

_TOKENS = re.compile(
    r"--[^\n]*(?:\n|$)|/\*.*?\*/|[xX]'(?:''|[^'])*'|'(?:''|[^'])*'|"
    r'"(?:""|[^"])*"|`(?:``|[^`])*`|\[(?:[^\]])*\]|'
    r"\b(?:0[xX][0-9a-fA-F](?:_?[0-9a-fA-F])*|"
    r"\d(?:_?\d)*(?:\.\d*(?:_?\d)*)?(?:[eE][+-]?\d(?:_?\d)*)?)\b",
    re.S,
)
_METHODS = frozenset(
    {
        "execute",
        "executemany",
        "executescript",
        "commit",
        "rollback",
        "__enter__",
        "__exit__",
        "fetchone",
        "fetchmany",
        "fetchall",
    }
)


def sql_shape(sql):
    """Redact literals/comments, including SQLite's double-quoted string form."""

    def replace(match):
        token = match.group()
        if token.startswith(("--", "/*")):
            return " "
        return "<quoted>" if token.startswith(('"', "`", "[")) else "?"

    value = " ".join(_TOKENS.sub(replace, sql).split())
    return re.sub(
        r"^(SAVEPOINT|RELEASE(?: SAVEPOINT)?|ROLLBACK TO(?: SAVEPOINT)?)\s+.+?;?$",
        r"\1 <savepoint>",
        value,
        flags=re.I,
    )


def statement_kind(shape):
    """Recognize a WITH-prefixed mutation instead of calling every CTE a read."""
    category = _category(shape)
    if category != "WITH":
        return category
    depth = 0
    for token in re.findall(r"[A-Za-z_][A-Za-z_0-9]*|[()]", shape):
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
        elif depth == 0 and token.upper() in {"SELECT", "INSERT", "UPDATE", "DELETE", "REPLACE"}:
            return token.upper()
    return "OTHER"


def primary_trace(call, statements):
    """Ignore an implicit BEGIN preceding a single execute's actual statement."""
    traces = call["traces"]
    if not traces:
        return None
    if len(traces) > 1 and statements[traces[0]["statement"]]["category"] == "BEGIN":
        return traces[1]
    return traces[0]


class NativeCallMeter(SQLiteMeter):
    def __init__(self, *, root=None):
        super().__init__(root=root, progress_interval=1000)
        self.calls = []
        self.phases = []
        self.exclusions = []
        self.leases = []
        self.statements = {}
        self.unassociated = Counter()
        self._statement_ids = {}
        self._equality_ids = {}
        self._key = secrets.token_bytes(32)
        self._pending = {}
        self._native_ids = {}
        self._phases = ContextVar("oauth_execution_phases", default=())
        self._fixture = ContextVar("oauth_execution_fixture", default=None)
        self._lease = ContextVar("oauth_execution_lease", default=None)

    @contextmanager
    def phase(self, name):
        parents = self._phases.get()
        row = dict(
            id=len(self.phases) + 1,
            parent=parents[-1] if parents else None,
            name=name,
            first_call=len(self.calls) + 1,
            outcome="open",
        )
        self.phases.append(row)
        token = self._phases.set((*parents, row["id"]))
        try:
            yield
        except BaseException:
            row["outcome"] = "raised"
            raise
        else:
            row["outcome"] = "returned"
        finally:
            row["last_call"] = len(self.calls)
            self._phases.reset(token)

    @contextmanager
    def fixture(self, name):
        row = dict(
            name=name,
            first_call=len(self.calls) + 1,
            parent=self._fixture.get(),
            window=self.active_window_name,
        )
        with self._lock:
            before = self._lifecycle.copy()
        self.exclusions.append(row)
        token = self._fixture.set(name)
        try:
            yield
        finally:
            row["last_call"] = len(self.calls)
            with self._lock:
                row["lifecycle"] = {
                    key: value - before[key] for key, value in self._lifecycle.items()
                }
            self._fixture.reset(token)

    @contextmanager
    def lease(self):
        row = dict(id=len(self.leases) + 1, first_call=len(self.calls) + 1)
        self.leases.append(row)
        token = self._lease.set(row["id"])
        try:
            yield
        finally:
            row["last_call"] = len(self.calls)
            self._lease.reset(token)

    def _sites(self, frame):
        result, prefix = [], str(self.root) + "/"
        while frame is not None:
            path = frame.f_code.co_filename
            if path.startswith(prefix):
                path = path[len(prefix) :]
                if path.startswith(("branespace/", "tests/")):
                    result.append(f"{path}:{frame.f_lineno}:{frame.f_code.co_name}")
            frame = frame.f_back
        return result

    def _record_native(self, frame, event, operation):
        super()._record_native(frame, event, operation)
        if not event.startswith("c_") or not (self.active_window_name or "").startswith("action."):
            return
        owner, name = getattr(operation, "__self__", None), getattr(operation, "__name__", None)
        if not isinstance(owner, (sqlite3.Connection, sqlite3.Cursor)) or name not in _METHODS:
            return
        stack = self._pending.setdefault(threading.get_ident(), [])
        if event == "c_call":
            connection = owner.connection if isinstance(owner, sqlite3.Cursor) else owner
            connection_id = self._native_ids.setdefault(id(connection), len(self._native_ids) + 1)
            row = dict(
                id=len(self.calls) + 1,
                window=self.active_window_name,
                method=name,
                receiver=type(owner).__name__,
                connection=connection_id,
                phases=self._phases.get(),
                fixture=self._fixture.get(),
                lease=self._lease.get(),
                in_transaction=connection.in_transaction,
                sites=self._sites(frame),
                native_parent=stack[-1][2]["id"] if stack else None,
                traces=[],
                outcome="open",
            )
            self.calls.append(row)
            stack.append((id(owner), name, row, connection))
        elif not stack or stack[-1][:2] != (id(owner), name):
            self._fail("native_call_stack_mismatch")
        else:
            _, _, row, connection = stack.pop()
            row["outcome"] = "returned" if event == "c_return" else "raised"
            row["in_transaction_after"] = connection.in_transaction

    def _record_statement(self, sql):
        super()._record_statement(sql)
        if not (self.active_window_name or "").startswith("action."):
            return
        normalized = sql_shape(sql)
        statement_id = self._statement_ids.get(normalized)
        if statement_id is None:
            statement_id = f"S{len(self.statements) + 1:03d}"
            self._statement_ids[normalized] = statement_id
            self.statements[statement_id] = dict(
                sql=normalized, category=_category(sql), kind=statement_kind(normalized)
            )
        # No digest, key, expanded SQL or parameter is copied into the report.
        digest = hmac.digest(self._key, sql.encode(), "sha256")
        equality = self._equality_ids.setdefault(digest, len(self._equality_ids) + 1)
        stack = self._pending.get(threading.get_ident(), ())
        if not stack:
            self.unassociated[statement_id] += 1
            self._fail("unassociated_sql_trace")
            return
        row = stack[-1][2]
        if (
            row["traces"]
            and row["traces"][-1]["statement"] == statement_id
            and (row["traces"][-1]["equality"] == equality)
        ):
            row["traces"][-1]["count"] += 1
        else:
            row["traces"].append(dict(statement=statement_id, equality=equality, count=1))

    def _check(self, primary):
        if any(self._pending.values()) and not self._errors.get("native_call_stack_unclosed"):
            self._fail("native_call_stack_unclosed")
        super()._check(primary)

    def direct_report(self):
        if any(self._pending.values()) and not self._errors.get("native_call_stack_unclosed"):
            self._fail("native_call_stack_unclosed")
        result = self.report()
        result.update(
            calls=self.calls,
            phases=self.phases,
            statements=self.statements,
            fixture_exclusions=self.exclusions,
            leases=self.leases,
            unassociated_trace_events=dict(self.unassociated),
        )
        return result
