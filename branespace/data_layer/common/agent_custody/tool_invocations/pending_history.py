"""Raw history inputs for one pending tool review in its existing phase.

The rejection query and value checks still run first. This program then reads
reservation locators and the complete Run prefix, but leaves canonical replay
and every original decoder in their scalar order. It owns no permission result
and keeps no rows after the caller's observation returns.
"""

from contextlib import closing, contextmanager
from importlib import import_module
from inspect import getattr_static
from types import FunctionType, MemberDescriptorType, MethodType

from branespace.data_layer.common.agent_custody.currentness.parents import _FIELDS
from branespace.data_layer.common.transactions.observations import (
    fixed_writer_reads_excluded,
    graph_reader_implementations,
)
from branespace.data_layer.common.transactions.phase import (
    StorageObservationPhase,
    _ClosedCommandPhase,
)
from branespace.data_layer.common.transactions.query_parts import cursor_records, statement
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_EVENT_SOURCE,
    TOOL_INVOCATION_RESERVED_EVENT,
    TOOL_PROPOSAL_REJECTED_EVENT,
)
from branespace.kernel.domain.tools.agent.values.primitives import MAX_TOOL_CALLS
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.invocations import ToolInvocationPersistenceError

_MOVE_PAGE = 64
_BOUND = MAX_TOOL_CALLS + 1 + _MOVE_PAGE + 1 + 3
_HISTORY_FIELDS = {
    "reservation": ("id", "sequence", "invocation_id"),
    "rejection": ("id",),
    **{name: _FIELDS[name] for name in ("move", "run", "job")},
}


def capture_history_readers(store_type, runtime_type, lineage_readers):
    """Called only at native module definition, never on first acquisition."""
    decoders = []
    for method, names in (
        ("list_moves_for_run", ("move_from_row", "_move")),
        ("get_run", ("run_from_row", "_run")),
        ("get_job", ("job_from_row", "_job")),
    ):
        namespace = vars(runtime_type)[method].__globals__
        name = next(name for name in names if name in namespace)
        decoders.append((namespace, name, namespace[name]))
    return graph_reader_implementations(store_type, runtime_type), tuple(decoders), lineage_readers


def _original(owner, implementation):
    kind, methods = implementation
    if type(owner) is not kind:
        return False
    if getattr_static(kind, "__getattribute__") is not object.__getattribute__ or any(
        "__getattr__" in base.__dict__ for base in kind.__mro__
    ):
        return False
    for name, descriptor in methods:
        if getattr_static(kind, name, None) is not descriptor:
            return False
        actual = getattr_static(owner, name, None)
        if actual is descriptor:
            continue
        if (
            type(descriptor) is not FunctionType
            or type(actual) is not MethodType
            or actual.__func__ is not descriptor
            or actual.__self__ is not owner
        ):
            return False
    return True


def _eligible(store, implementations):
    readers, decoders, lineage_readers = implementations
    # No instance lookup precedes the original class/descriptor checks.
    if not _original(store, readers[0]):
        return False

    def plain(owner, names):
        absent = object()
        return all(
            (value := getattr_static(type(owner), name, absent)) is absent
            or value is None
            or type(value) is MemberDescriptorType
            for name in names
        )

    if not plain(
        store, ("_runtime", "_connection", "_transactions", "_approvals", "_branes", "_relations")
    ):
        return False
    values = vars(store)
    runtime = values.get("_runtime")
    if not _original(runtime, readers[1]):
        return False
    if vars(runtime).get("_connection") is not values.get("_connection"):
        return False
    approval = values.get("_approvals")
    if not _original(approval, lineage_readers[1]) or not plain(
        approval,
        (
            "_branes",
            "_delegations",
            "_remembered",
            "_transactions",
            "_connection",
        ),
    ):
        return False
    a = vars(approval)
    owners = (
        store,
        approval,
        a.get("_branes"),
        values.get("_branes"),
        values.get("_relations"),
        runtime,
        a.get("_delegations"),
        a.get("_remembered"),
    )
    if any(
        not _original(owner, pin) or not plain(owner, ("_connection", "_db", "_events", "_branes"))
        for owner, pin in zip(owners, lineage_readers[:8], strict=True)
    ):
        return False
    nested = tuple(vars(owner).get(name) for owner in owners[6:] for name in ("_events", "_branes"))
    if any(
        not _original(owner, pin) or not plain(owner, ("_connection", "_db"))
        for owner, pin in zip(nested, lineage_readers[8:], strict=True)
    ):
        return False
    if any(
        vars(owner).get("_connection", vars(owner).get("_db")) is not values.get("_connection")
        for owner in (*owners, *nested)
    ):
        return False
    return a.get("_transactions") is values.get("_transactions") and all(
        namespace.get(name) is original for namespace, name, original in decoders
    )


def read_budget_parents(store, run_id, job_id, history, implementations, *, pending_move_id=None):
    if history is not None:
        moves = history.moves()
        run, job = history.parents()
        return moves, run, job
    if pending_move_id is not None:
        from .commands import reserved_move_prefix

        parents = reserved_move_prefix(store, run_id, job_id, pending_move_id)
        if parents is not None:
            return parents
    runtime = store._runtime
    if _original(runtime, implementations[0][1]) and all(
        namespace.get(name) is original for namespace, name, original in implementations[1]
    ):
        # A READ COMMITTED writer takes this statement at the point it needs
        # the prefix. No rows are borrowed from an earlier reservation read.
        prefix = runtime.get_job_run_moves(job_id, run_id, prefix_limit=_MOVE_PAGE + 1)
        if prefix is not NotImplemented:
            job, run, moves = prefix
            if len(moves) <= _MOVE_PAGE:
                return moves, run, job
    return runtime.list_moves_for_run(run_id), runtime.get_run(run_id), runtime.get_job(job_id)


@contextmanager
def pending_history_inputs(store, *, dialect, implementations, reservations_query):
    """Decline unsupported readers before the program's first statement."""
    if not _eligible(store, implementations):
        yield None
        return
    transactions = store._transactions
    phase = transactions._storage_phase
    fixed = (
        type(phase) is _ClosedCommandPhase
        and getattr(phase, "_native_invocation_command", False)
        and getattr(phase, "_invocation_store", None) is store
    )
    if (
        not fixed
        and type(phase) is not StorageObservationPhase
        or phase.session.tool_invocations is not store
        or phase.session.transactions is not transactions
        or phase.session._connection is not store._connection
    ):
        yield None
        return
    from branespace.data_layer.common.agent_custody.tool_invocations.pending_inputs import (
        for_reader,
    )

    program = None if fixed else for_reader(store)
    if program is not None:
        yield program.history
        return
    # Ordinary OAuth proposals and consumption writers use the same ordinal
    # validator. Its input rows need only this snapshot, independently of the
    # presenter's policy or the source's authentication class.
    if phase.scope is not None and not fixed_writer_reads_excluded(phase.session):
        yield None
        return
    inputs = _PendingHistoryInputs(store, phase, dialect, implementations, reservations_query)
    try:
        yield inputs
    finally:
        inputs.close()


class _PendingHistoryInputs:
    def __init__(self, store, phase, dialect, implementations, reservations_query, *, review=None):
        self.store, self.phase, self.dialect = store, phase, dialect
        self.implementations, self.reservations_query = implementations, reservations_query
        self.review = review
        self.connection, self.transactions = store._connection, store._transactions
        self.groups = self.run_id = self.selectors = None
        self.closed = False
        self.checkpoint = phase.read_checkpoint(phase.scope)

    def close(self):
        self.closed = True
        self.groups = None
        self.review = None

    def _require(self):
        if (
            self.closed
            or self.transactions._storage_phase is not self.phase
            or self.store._connection is not self.connection
            or self.store._transactions is not self.transactions
            or self.phase.session.tool_invocations is not self.store
            or not _eligible(self.store, self.implementations)
        ):
            raise TransactionScopeError("Pending history lost its original observation owner.")
        self.phase.require_scope(self.phase.scope)
        self.phase.require_read_unchanged(self.phase.scope, self.checkpoint)

    def acquire(self, *, run_id, job_id, rejection=None):
        self._require()
        selectors = run_id, job_id, rejection
        if self.groups is not None:
            if self.review is None or self.selectors != selectors:
                raise TransactionScopeError("Pending history inputs were already acquired.")
            return self._reservations()
        parts = _parts(run_id, job_id, self.dialect, self.reservations_query, rejection=rejection)
        if (
            self.review is not None
            and self.review.rows is None
            and (run_id, job_id) == (self.review.run_id, self.review.job_id)
        ):
            records = self.review.acquire_with_history(parts)
            if len(records) > _BOUND:
                raise ToolInvocationPersistenceError("tool_invocation_dependency_overflow")
        else:
            query, parameters = statement(parts, dialect=self.dialect, maximum_rows=_BOUND)
            records = _read(self.connection, query, parameters, self.dialect, _BOUND)
        self._require()
        groups = {kind: [] for kind in _HISTORY_FIELDS}
        for row in records:
            kind = row["record_role"].removeprefix("pending_history_")
            if kind not in groups:
                raise ToolInvocationPersistenceError("tool_invocation_dependency_invalid")
            groups[kind].append(
                {field: row[f"pending_history_{kind}_{field}"] for field in _HISTORY_FIELDS[kind]}
            )
        # Do not decode, validate a later parent, or collapse duplicate locator
        # values here. The original scalar program selects its first refusal.
        self.groups, self.run_id, self.selectors = groups, run_id, selectors
        return self._reservations()

    def _reservations(self):
        return tuple(
            dict(row) for row in sorted(self.groups["reservation"], key=lambda row: row["sequence"])
        )

    def rejected(self):
        self._require()
        return bool(self.groups["rejection"])

    def moves(self):
        self._require()
        rows = sorted(self.groups["move"], key=lambda row: row["sequence"])
        if len(rows) > _MOVE_PAGE:
            # The existing journal requires the complete prefix, not a new cap
            # or a last-Move summary. Continue bounded raw pages to actual EOF.
            rows = rows[:_MOVE_PAGE]
            while True:
                bind = ":run_id" if self.dialect in ("sqlite", "oracle") else "%(run_id)s"
                table = "[__core__].[moves]" if self.dialect == "sqlserver" else "moves"
                query = "SELECT * FROM " + table + " WHERE run_id=" + bind + " ORDER BY sequence"
                query += (
                    f" OFFSET {len(rows)} ROWS FETCH NEXT {_MOVE_PAGE} ROWS ONLY"
                    if self.dialect in ("oracle", "sqlserver")
                    else f" LIMIT {_MOVE_PAGE} OFFSET {len(rows)}"
                )
                page = _read(
                    self.connection, query, {"run_id": self.run_id}, self.dialect, _MOVE_PAGE
                )
                self._require()
                rows.extend(page)
                if len(page) < _MOVE_PAGE:
                    break
        decoder = self.implementations[1][0][2]
        result = tuple(decoder(row) for row in rows)
        self._require()
        return result

    def parents(self):
        self._require()
        result = []
        for kind, (_, _, decoder) in zip(("run", "job"), self.implementations[1][1:], strict=True):
            rows = self.groups[kind]
            if len(rows) > 1:
                raise ToolInvocationPersistenceError("tool_invocation_dependency_ambiguous")
            result.append(None if not rows else decoder(rows[0]))
        self._require()
        return tuple(result)


def _read(connection, query, parameters, dialect, bound):
    if dialect in ("sqlite", "postgresql"):
        with closing(connection.execute(query, parameters)) as cursor:
            records = cursor_records(cursor, bound + 1)
    else:
        records = import_module(f"branespace.data_layer.{dialect}.database.statements").rows(
            connection,
            query,
            parameters,
        )
    if len(records) > bound:
        raise ToolInvocationPersistenceError("tool_invocation_dependency_overflow")
    return records


def _parts(run_id, job_id, dialect, reservations_query, *, rejection=None):
    def bind(name):
        return ":" + name if dialect in ("sqlite", "oracle") else "%(" + name + ")s"

    parameters = {
        "pending_source": TOOL_INVOCATION_EVENT_SOURCE,
        "pending_kind": TOOL_INVOCATION_RESERVED_EVENT,
        "pending_run": run_id,
        "pending_limit": MAX_TOOL_CALLS + 1,
        "pending_job": job_id,
    }
    # This is the native store's unchanged, fixed reservation selector. Only
    # named bindings and the event's ordering/identity columns are added.
    query = reservations_query.replace("SELECT ", "SELECT id, sequence, ", 1)
    for index, name in enumerate(
        ("pending_source", "pending_kind", "pending_run", "pending_limit"), 1
    ):
        placeholder = {"oracle": f":{index}", "sqlite": "?", "postgresql": "%s"}.get(
            dialect, f"%({index})s"
        )
        if placeholder not in query:
            raise ToolInvocationPersistenceError("tool_invocation_history_selector_invalid")
        query = query.replace(placeholder, bind(name), 1)

    def table(name):
        return "[__core__].[" + name + "]" if dialect == "sqlserver" else name

    query = query.replace("FROM events ", "FROM " + table("events") + " ")
    move_query = (
        "SELECT * FROM "
        + table("moves")
        + " WHERE run_id="
        + bind("pending_run")
        + " ORDER BY sequence"
    )
    move_query += (
        f" FETCH FIRST {_MOVE_PAGE + 1} ROWS ONLY"
        if dialect == "oracle"
        else f" OFFSET 0 ROWS FETCH NEXT {_MOVE_PAGE + 1} ROWS ONLY"
        if dialect == "sqlserver"
        else f" LIMIT {_MOVE_PAGE + 1}"
    )
    queries = {
        "reservation": query,
        "move": move_query,
        "run": "SELECT * FROM " + table("runs") + " WHERE id=" + bind("pending_run"),
        "job": "SELECT * FROM " + table("jobs") + " WHERE id=" + bind("pending_job"),
    }
    if rejection is not None:
        identity, rejected_query = rejection
        if rejected_query.count("1 FROM events ") != 1:
            raise ToolInvocationPersistenceError("tool_invocation_history_selector_invalid")
        rejected_query = rejected_query.replace(
            "1 FROM events ", "id FROM " + table("events") + " "
        )
        for index, name in enumerate(("rejected_kind", "rejected_move"), 1):
            marker = {"oracle": f":{index}", "sqlite": "?", "postgresql": "%s"}.get(
                dialect, f"%({index})s"
            )
            if marker not in rejected_query:
                raise ToolInvocationPersistenceError("tool_invocation_history_selector_invalid")
            rejected_query = rejected_query.replace(marker, bind(name), 1)
        queries["rejection"] = rejected_query
        parameters.update(rejected_kind=TOOL_PROPOSAL_REJECTED_EVENT, rejected_move=identity)
    parts = []
    for kind, query in queries.items():
        name, alias = "pending_history_" + kind, "v_" + kind
        position = "sequence" if kind in ("reservation", "move") else "0"
        parts.append(
            (
                [name + " AS (" + query + ")"],
                [
                    f"SELECT '{name}' AS record_role,id AS record_key,{position} AS record_position FROM {name}"
                ],
                [f"{alias}.{field} AS {name}_{field}" for field in _HISTORY_FIELDS[kind]],
                [f"LEFT JOIN {name} {alias} ON k.record_role='{name}' AND {alias}.id=k.record_key"],
                parameters if not parts else {},
            )
        )
    return tuple(parts)
