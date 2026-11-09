"""Finite raw inputs for one exact pending-review validation program.

The application still runs its ordinary validators. These rows are lent only
to the named original participants in this writer, and are discarded before
the review owner writes or releases a result. No permission verdict is kept.
"""

from contextlib import contextmanager
from inspect import getattr_static
from types import FunctionType, MemberDescriptorType, MethodType

from branespace.data_layer.agent_custody.tool_invocations.pending_history import (
    _eligible,
    _original,
    _PendingHistoryInputs,
)
from branespace.data_layer.transactions.fact_readers import (
    MAX_FACT_ROWS,
    _authority_rename,
    _snapshot_bound,
    decode_heads,
    grant_value,
    installed_fact_components,
)
from branespace.data_layer.transactions.phase import StorageObservationPhase
from branespace.data_layer.transactions.query_parts import preparation_frontier_part, statement
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_ABSENT = object()


def _fields(owner, names):
    return all((value := getattr_static(type(owner), name, _ABSENT)) is _ABSENT
               or value is None or type(value) is MemberDescriptorType for name in names)


def _readers(*classes):
    # Session read dispatch may be inherited; pin its original descriptors at
    # adapter definition, including the PostgreSQL relevance mixin.
    return tuple((kind, tuple((name, value) for name, value in {
        name: value for base in reversed(kind.__mro__) for name, value in vars(base).items()
    }.items() if type(value) in (FunctionType, staticmethod, classmethod, property))) for kind in classes)


class PendingReviewAdapter:
    """Definition-time dispatch pins for this adapter's finite input readers."""

    def __init__(self, dialect, session, transactions, runtime, grants, preparation, invocations):
        self.dialect = dialect
        self.readers = _readers(
            session, transactions, runtime, grants, preparation, invocations,
        )
        self.history = vars(invocations)["available_call_ordinal"].__globals__
        native = vars(grants)["get_current_set_with_event_revisions"].__globals__
        self.rows = None if "PermissionRows" not in native else (
            _readers(native["PermissionRows"])[0], native["SCOPED_KEYS"],
        )

    def original(self, session):
        if not _original(session, self.readers[0]) or not _fields(session, (
            "transactions", "runtime", "scoped_permissions", "preparation_changes",
            "tool_invocations", "_connection", "_preparation_snapshot_active",
        )):
            return False
        owners = (session, session.transactions, session.runtime, session.scoped_permissions,
                  session.preparation_changes, session.tool_invocations)
        if any(not _original(owner, pin) for owner, pin in zip(owners, self.readers, strict=True)):
            return False
        if any(not _fields(owner, ("_connection", "_transactions")) for owner in owners[1:]):
            return False
        if any(owner._connection is not session._connection for owner in owners[1:]):
            return False
        reader = session.preparation_changes
        if not _fields(reader, ("_is_snapshot_active",)):
            return False
        callback = vars(reader).get("_is_snapshot_active")
        original = dict(self.readers[0][1])["_preparation_snapshot_current"]
        if (type(callback) is not MethodType or callback.__self__ is not session
                or callback.__func__ is not original or type(session._preparation_snapshot_active) is not bool):
            return False
        if self.rows is not None:
            store = session.scoped_permissions
            if not _fields(store, ("_rows",)):
                return False
            rows = store._rows
            if (not _original(rows, self.rows[0])
                    or not _fields(rows, ("connection", "transactions", "keys", "table"))
                    or rows.connection is not session._connection
                    or rows.transactions is not session.transactions
                    or rows.keys is not self.rows[1]
                    or type(rows.table) is not str or rows.table != "scoped_permission_grants"):
                return False
        return _eligible(session.tool_invocations, self.history["_PENDING_HISTORY_READERS"])

    @contextmanager
    def open(self, session, *, scope, job_id, run_id, profile_cursor, runtime_cursor, grants):
        if not self.original(session):
            yield None
            return
        phase = session.transactions._storage_phase
        if (type(phase) is not StorageObservationPhase or scope is None or phase.scope is not scope
                or phase.session is not session):
            yield None
            return
        if (type(grants) is not tuple or not 1 <= len(grants) <= 16
                or any(type(grant) is not ScopedPermissionGrant for grant in grants)
                or len(set(grants)) != len(grants)
                or any(type(cursor) is not ProfilePreparationChangeCursor
                       for cursor in (profile_cursor, runtime_cursor))
                or any(type(value) is not str for value in (job_id, run_id))):
            raise ValueError("Pending review input selectors are invalid.")
        for cursor in (profile_cursor, runtime_cursor):
            if (cursor.store_id, cursor.history_id) != (
                phase.observation.history.identity.store_id, phase.observation.history.history_id,
            ):
                raise ValueError("Pending review inputs belong to another history.")
        if getattr(phase, "_pending_review_inputs", None) is not None:
            raise TransactionScopeError("Pending review inputs cannot be reentered.")
        program = _PendingReviewInputs(self, session, phase, job_id, run_id,
                                       profile_cursor, runtime_cursor, grants)
        phase._pending_review_inputs = program
        try:
            yield program
            program.require()
            phase.require_unchanged(scope, program.checkpoint)
        finally:
            program.close()
            phase._pending_review_inputs = None


class _PendingReviewInputs:
    def __init__(self, adapter, session, phase, job_id, run_id, profile_cursor, runtime_cursor, grants):
        self.adapter, self.session, self.phase = adapter, session, phase
        self.job_id, self.run_id, self.grants = job_id, run_id, grants
        self.frontiers = ((profile_cursor, False), (runtime_cursor, True))
        self.closed, self.rows = False, None
        self.admission_rows = None
        self.binding, self.known = None, ()
        self.checkpoint = phase.checkpoint(phase.scope)
        self.history = _PendingHistoryInputs(
            session.tool_invocations, phase, adapter.dialect,
            adapter.history["_PENDING_HISTORY_READERS"], adapter.history["_PENDING_RESERVATIONS_QUERY"],
        )

    def require(self):
        if (self.closed or self.session.transactions._storage_phase is not self.phase
                or getattr(self.phase, "_pending_review_inputs", None) is not self
                or not self.adapter.original(self.session)):
            raise TransactionScopeError("Pending review inputs lost their original owner.")
        self.phase.require_scope(self.phase.scope)

    def close(self):
        self.closed, self.rows = True, None
        self.admission_rows = None
        self.binding, self.known = None, ()
        self.history.close()

    def _metadata(self):
        self.require()
        if self.rows is None:
            parts = tuple(preparation_frontier_part(
                cursor, index, runtime_only=runtime_only, dialect=self.adapter.dialect,
                namespace="pending_review",
            ) for index, (cursor, runtime_only) in enumerate(self.frontiers))
            self.binding = _snapshot_bound(self.session.scoped_permissions)
            scope, components = ((None, installed_fact_components(self.adapter.dialect))
                                 if self.binding is None else self.binding)
            self.known = tuple(None if scope is None else scope.known(grant) for grant in self.grants)
            # Preserve the ordinary set reader's protected invalidation heads
            # and warm/cold payload selection, without decoding a later grant.
            for index, (grant, known) in enumerate(zip(self.grants, self.known, strict=True)):
                prefix = f"authority_grant_{index}_"
                raw = [] if scope is None else [components.head_parts(grant=grant)]
                raw.append(components.grants.current_grant_query_parts(
                    grant, known_head=None if scope is None else (-1, -1) if known is None else known.head,
                ))
                for part in raw:
                    part = (part[0], [key.replace("SELECT 'operation_grant','1',NULL",
                        "SELECT 'operation_grant' AS record_role,'1' AS record_key,NULL AS record_position")
                        for key in part[1]], *part[2:])
                    part = _authority_rename(part, "retention_", prefix + "retention_")
                    parts += (_authority_rename(part, "operation_", prefix),)
            bound = len(self.frontiers) + 2 * len(self.grants)
            if components.storage_acquire is None:
                parts = (components.storage_parts(expected_history=self.session._expected_history, cursor=None), *parts)
            else:
                # Preserve Oracle's established locator/payload plan. No wide
                # storage plan or native witness rule is changed by this owner.
                self.admission_rows = components.storage_acquire(
                    read=lambda sql, values: components.read(self.session._connection, sql, values),
                    expected_history=self.session._expected_history, cursor=None,
                )
            query, values = statement(parts, dialect=self.adapter.dialect, maximum_rows=MAX_FACT_ROWS)
            records = components.read(self.session._connection, query, values)
            if self.admission_rows is None:
                self.admission_rows = tuple(row for row in records if row["record_role"].startswith("storage_"))
            self.rows = tuple(row for row in records if not row["record_role"].startswith("storage_"))
            if len(self.rows) > bound:
                raise ValueError("Pending review metadata exceeds its row bound.")
            self.require()
        return self.rows

    def frontier(self, reader, cursor, runtime_only, decode):
        self.require()
        if reader is not self.session.preparation_changes:
            return NotImplemented
        if (cursor, runtime_only) not in self.frontiers:
            return NotImplemented
        index = self.frontiers.index((cursor, runtime_only))
        prefix = f"pending_review_{index}_"
        result = []
        rows = self._metadata()
        components = installed_fact_components(self.adapter.dialect)
        observation = components.storage_decode(self.admission_rows, **decode)
        for row in rows:
            if row["record_role"].startswith(prefix):
                result.append({
                    (key.replace(prefix, "confirmed_preparation_0_", 1) if key.startswith(prefix) else key):
                    (value.replace(prefix, "confirmed_preparation_0_", 1)
                     if key == "record_role" else value)
                    for key, value in row.items()
                    if key.startswith(prefix) or key in ("record_role", "record_key", "record_position")
                })
        return observation, tuple(result)

    def grant_set(self, store, grants, dialect):
        self.require()
        if store is not self.session.scoped_permissions or dialect != self.adapter.dialect:
            return NotImplemented
        if any(grant not in self.grants for grant in grants):
            return NotImplemented
        rows = self._metadata()
        scope, components = (None, installed_fact_components(dialect)) if self.binding is None else self.binding
        result = []
        for grant in grants:
            index = self.grants.index(grant)
            prefix = f"authority_grant_{index}_"
            selected = []
            for row in rows:
                if not row["record_role"].startswith(prefix):
                    continue
                value = {key.removeprefix(prefix): item for key, item in row.items() if key.startswith(prefix)}
                value.update((key, row[key]) for key in ("record_key", "record_position"))
                role = row["record_role"].removeprefix(prefix)
                value["record_role"] = role if role.startswith("retention_") else "operation_" + role
                selected.append({(key if key.startswith(("retention_", "record_")) else "operation_" + key): item
                                 for key, item in value.items()})
            heads = tuple(row for row in selected if row["record_role"].startswith("retention_"))
            payload = tuple(row for row in selected if not row["record_role"].startswith("retention_"))
            # This is the original decoder at the original set-reader point,
            # not early decoding of later grants while validating a frontier.
            if scope is None:
                result.append(components.grants.decode_current_grant_records(payload, grant))
            else:
                _, head = decode_heads(heads, grant=grant)
                result.append(grant_value(scope, grant, head, self.known[index], payload,
                                          components.grants.decode_current_grant_records))
        return tuple(result)


def for_reader(reader):
    transactions = vars(reader).get("_transactions")
    phase = getattr(transactions, "_storage_phase", None)
    if type(phase) is not StorageObservationPhase:
        return None
    value = getattr(phase, "_pending_review_inputs", None)
    if value is None:
        return None
    if type(value) is not _PendingReviewInputs:
        raise TransactionScopeError("Pending review input owner is invalid.")
    value.require()
    return value


def grant_set_inputs(store, grants, *, dialect):
    program = for_reader(store)
    return NotImplemented if program is None else program.grant_set(store, grants, dialect)


def frontier_inputs(reader, cursor, runtime_only, decode):
    if reader is None:
        return NotImplemented
    program = for_reader(reader)
    return NotImplemented if program is None else program.frontier(reader, cursor, runtime_only, decode)


def parent_input(store, kind, identity):
    if type(identity) is not str:
        return NotImplemented
    program = for_reader(store)
    if program is None:
        return NotImplemented
    if store is not program.session.runtime or identity != getattr(program, kind + "_id"):
        return NotImplemented
    program.require()
    if program.history.groups is None:
        return NotImplemented
    rows = program.history.groups[kind]
    if len(rows) > 1:
        raise ValueError("Pending review parents are ambiguous.")
    return None if not rows else rows[0]
