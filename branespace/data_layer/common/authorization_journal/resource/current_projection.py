"""Atomic, rebuildable resource-custody projections; never a second lease owner."""

from contextlib import contextmanager

from branespace.data_layer.common.authorization_journal.ceremony.projection.access import (
    ProjectionAccess,
)
from branespace.data_layer.common.authorization_journal.resource.current_facts import (
    DIRECT_EVENT,
    MAX_RESOURCE_EVENTS,
    RESOURCE_EVENT_TYPES,
    resource_coordinate,
    resource_current_fact,
    resource_event_candidate,
)
from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
    OAuthResourceUseUnavailable,
)

CURRENT = "oauth_resource_use_current"
BINDINGS = "oauth_resource_use_bindings"
GLOBAL = "oauth_resource_use_global"
MARKER = "oauth_resource_use_projection_state"
BINDING_COLUMNS = (
    "binding_digest",
    "first_event_id",
    "last_resource_kind",
    "last_resource_id",
    "last_event_id",
    "last_sequence",
    "held_refresh_count",
    "held_replacement_count",
)


class _DirectProjectionWitness:
    """One fixed writer's validated before-state; never a reusable append permit."""

    def __init__(self, phase, facts, trace):
        from branespace.data_layer.common.transactions.phase import _ClosedCommandPhase

        from .observation import ResourcePhaseFacts
        from .projection_query import _BeforeAppend

        if (
            type(phase) is not _ClosedCommandPhase
            or type(facts) is not ResourcePhaseFacts
            or type(facts._projection) is not _BeforeAppend
            or facts.storage_observation is not phase.observation
            or trace["invocation_id"] != facts.invocation_id
        ):
            raise OAuthResourceUseUnavailable
        facts.require_issued()
        phase.require_scope(phase.scope)
        self.phase, self.before, self.trace = phase, facts._projection, trace
        self.prefix = () if facts.invocation is None else facts.invocation.events
        self._state = "ready"
        self._event = None

    def require_append(self, connection, event_type, actor_id, source, payload, dialect):
        from .direct_invocations import SOURCE

        self.phase.require_scope(self.phase.scope)
        if (
            self._state != "ready"
            or connection is not self.phase.session._connection
            or dialect != self.phase._dialect
            or event_type != DIRECT_EVENT
            or source != SOURCE
            or actor_id != self.trace["caller_plugin_id"]
            or payload != self.trace
        ):
            raise OAuthResourceUseUnavailable
        self._state = "appending"

    def consume(self, connection, event, dialect):
        from .direct_invocations import SOURCE

        self.phase.require_scope(self.phase.scope)
        if (
            self._state != "appending"
            or connection is not self.phase.session._connection
            or dialect != self.phase._dialect
            or event.event_type != DIRECT_EVENT
            or event.source != SOURCE
            or event.actor_id != self.trace["caller_plugin_id"]
            or event.payload != self.trace
            or event.sequence <= self.before.head["last_sequence"]
        ):
            raise OAuthResourceUseUnavailable
        self._state = "consumed"
        self._event = event
        # The canonical insert and its projections share this exact transaction.
        # No host callback runs between the acquired prefix and this native row.
        first = self.before.first
        if self.before.binding is None and not first:
            first = ({"id": event.id},)
        previous = self.before.head
        tails = ({"id": event.id, "sequence": event.sequence},)
        if previous["last_event_id"] is not None:
            tails += ({"id": previous["last_event_id"], "sequence": previous["last_sequence"]},)
        return (
            previous,
            tails,
            (*self.prefix, event),
            (
                self.before.current,
                self.before.binding,
                first,
            ),
        )

    def require_consumed(self, event):
        self.phase.require_scope(self.phase.scope)
        if self._state != "consumed" or self._event is not event:
            raise OAuthResourceUseUnavailable


def require_direct_projection_witness(
    witness, connection, *, event_type, actor_id, source, payload, dialect
):
    if type(witness) is not _DirectProjectionWitness:
        raise OAuthResourceUseUnavailable
    witness.require_append(connection, event_type, actor_id, source, payload, dialect)


@contextmanager
def direct_projection_command(witness):
    """A failed fragment poisons the exact whole-command writer before rethrow."""
    if type(witness) is not _DirectProjectionWitness or witness._state != "appending":
        raise OAuthResourceUseUnavailable
    witness.phase.require_scope(witness.phase.scope)
    try:
        yield
    except BaseException:
        witness._state = "failed"
        witness.phase.close()
        raise


def _components(connection, dialect):
    # The admitted adapter chooses these closed implementations. No feature
    # provider or user value supplies a module or database routine.
    if dialect == "sqlite":
        from branespace.data_layer.sqlite.substrate.events.store import event_from_row as event
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork as Uow
    elif dialect == "postgresql":
        from branespace.data_layer.postgresql.substrate.events import _event as event
        from branespace.data_layer.postgresql.transactions.unit_of_work import (
            PostgreSQLUnitOfWork as Uow,
        )
    elif dialect == "mysql":
        from branespace.data_layer.mysql.substrate.events import _event as event
        from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork as Uow
    elif dialect == "oracle":
        from branespace.data_layer.oracle.substrate.events import _event as event
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork as Uow
    elif dialect == "sqlserver":
        from branespace.data_layer.sqlserver.substrate.events import _event as event
        from branespace.data_layer.sqlserver.transactions.unit_of_work import (
            SQLServerUnitOfWork as Uow,
        )
    else:
        raise OAuthResourceUseUnavailable
    return ProjectionAccess(connection, dialect, event), Uow


def _bound(sql, limit, dialect):
    if dialect == "sqlserver":
        return sql.replace("SELECT ", f"SELECT TOP ({limit}) ", 1)
    return sql + (f" FETCH FIRST {limit} ROWS ONLY" if dialect == "oracle" else f" LIMIT {limit}")


def _single(access, table, predicate, parameters):
    rows = access.read(
        _bound("SELECT * FROM " + table + " WHERE " + predicate, 2, access.dialect), parameters, 2
    )
    if len(rows) > 1:
        raise OAuthResourceUseUnavailable
    return None if not rows else rows[0]


def _marker(access):
    row = _single(access, MARKER, "singleton=1", {})
    if row not in (
        {"singleton": 1, "format_version": 1, "complete": 0},
        {"singleton": 1, "format_version": 1, "complete": 1},
    ):
        raise OAuthResourceUseUnavailable
    return row["complete"]


def _change_statement(access, table, before, after, prefix=""):
    columns = tuple(after)
    new, old = prefix + "new_", prefix + "old_"
    parameters = {new + key: value for key, value in after.items()}
    if before is None:
        sql = (
            "INSERT INTO "
            + table
            + " ("
            + ",".join(columns)
            + ") VALUES ("
            + ",".join(access.bind(new + key) for key in columns)
            + ")"
        )
    else:
        predicates = []
        for key, value in before.items():
            if value is None:
                predicates.append(key + " IS NULL")
            else:
                parameters[old + key] = value
                predicates.append(key + "=" + access.bind(old + key))
        sql = (
            "UPDATE "
            + table
            + " SET "
            + ",".join(key + "=" + access.bind(new + key) for key in columns)
            + " WHERE "
            + " AND ".join(predicates)
        )
    return sql, parameters


def _persist(access, table, before, after):
    if access.write(*_change_statement(access, table, before, after)) != 1:
        raise OAuthResourceUseUnavailable


def _lineage(access, coordinate, *, through=None):
    parameters = dict(kind=coordinate[0], identity=coordinate[1])
    query = (
        "SELECT * FROM events WHERE oauth_use_kind="
        + access.bind("kind")
        + " AND oauth_use_identity="
        + access.bind("identity")
    )
    if through is not None:
        query += " AND sequence<=" + access.bind("through_sequence")
        parameters["through_sequence"] = through
    rows = access.read(
        _bound(query + " ORDER BY sequence", MAX_RESOURCE_EVENTS + 1, access.dialect),
        parameters,
        MAX_RESOURCE_EVENTS + 1,
    )
    return tuple(access.event(row) for row in rows)


def _resource_changes(access, event, events, *, observed=None):
    coordinate = resource_coordinate(event)
    before = resource_current_fact(events[:-1]) if len(events) > 1 else None
    after = resource_current_fact(events)
    actual = (
        observed[0]
        if observed is not None
        else _single(
            access,
            CURRENT,
            "resource_kind=" + access.bind("kind") + " AND resource_id=" + access.bind("identity"),
            dict(kind=coordinate[0], identity=coordinate[1]),
        )
    )
    if actual != (None if before is None else before.row()):
        raise OAuthResourceUseUnavailable
    if after is None:
        if before is not None:
            raise OAuthResourceUseUnavailable
        return ()
    row = (
        observed[1]
        if observed is not None
        else _single(
            access,
            BINDINGS,
            "binding_digest=" + access.bind("binding"),
            {"binding": after.binding_digest},
        )
    )
    if row is None:
        if before is not None:
            raise OAuthResourceUseUnavailable
        # Missing aggregates cannot be reconstructed opportunistically after
        # earlier resources disappeared. Only the first canonical reservation
        # for this binding may introduce the row.
        first = (
            observed[2]
            if observed is not None
            else access.read(
                _bound(
                    "SELECT id FROM events WHERE oauth_use_binding="
                    + access.bind("binding")
                    + " ORDER BY sequence",
                    1,
                    access.dialect,
                ),
                {"binding": after.binding_digest},
                1,
            )
        )
        if len(first) != 1 or first[0]["id"] != after.reservation_event_id:
            raise OAuthResourceUseUnavailable
        counts, first_event = (0, 0), after.reservation_event_id
    else:
        if row["binding_digest"] != after.binding_digest:
            raise OAuthResourceUseUnavailable
        counts = tuple(row[name] for name in ("held_refresh_count", "held_replacement_count"))
        if any(type(value) is not int or value < 0 for value in counts) or counts[1] > counts[0]:
            raise OAuthResourceUseUnavailable
        first_event = row["first_event_id"]
    old_flags = (0, 0) if before is None else (before.held_refresh, before.held_replacement)
    flags = after.held_refresh, after.held_replacement
    updated = tuple(
        count + new - old for count, new, old in zip(counts, flags, old_flags, strict=True)
    )
    if min(updated) < 0 or updated[1] > updated[0]:
        raise OAuthResourceUseUnavailable
    binding = dict(
        zip(
            BINDING_COLUMNS,
            (
                after.binding_digest,
                first_event,
                after.resource_kind,
                after.resource_id,
                event.id,
                event.sequence,
                *updated,
            ),
            strict=True,
        )
    )
    return ((CURRENT, actual, after.row()), (BINDINGS, row, binding))


def project_event(connection, event, *, dialect, _witness=None):
    """Called inside the existing canonical append savepoint, before acknowledgement."""
    if not resource_event_candidate(event.event_type, event.payload):
        return
    access, _ = _components(connection, dialect)
    observed = None
    if _witness is not None:
        if type(_witness) is not _DirectProjectionWitness:
            raise OAuthResourceUseUnavailable
        head, tails, events, observed = _witness.consume(connection, event, dialect)
    else:
        from .projection_query import resource_projection_inputs

        head, tails, events, observed = resource_projection_inputs(access, event)
    expected = None if len(tails) == 1 else tails[1]
    if (
        not tails
        or tails[0] != {"id": event.id, "sequence": event.sequence}
        or head
        != {
            "singleton": 1,
            "last_event_id": None if expected is None else expected["id"],
            "last_sequence": 0 if expected is None else expected["sequence"],
        }
    ):
        raise OAuthResourceUseUnavailable
    if not events or events[-1].id != event.id:
        raise OAuthResourceUseUnavailable
    changes = _resource_changes(access, event, events, observed=observed)
    frontier = GLOBAL, head, dict(singleton=1, last_event_id=event.id, last_sequence=event.sequence)
    if changes:
        from .projection_batch import persist_resource_event

        persist_resource_event(access, (*changes, frontier))
    else:
        _persist(access, *frontier)


def complete_projection(connection, *, dialect, require_custody=None):
    return _complete_projection(
        connection, dialect=dialect, require_custody=require_custody, rebuild=False
    )


def rebuild_projection(connection, *, dialect, require_custody=None):
    """Explicit maintenance only: audit all canonical prefixes and replace derived rows atomically."""
    return _complete_projection(
        connection, dialect=dialect, require_custody=require_custody, rebuild=True
    )


def _complete_projection(connection, *, dialect, require_custody, rebuild):
    """Explicit maintenance audit/backfill; ordinary reads never repair state."""
    access, uow = _components(connection, dialect)
    if require_custody is not None:
        require_custody()
    if _marker(access) and not rebuild:
        return
    with uow(connection).transaction():
        if require_custody is not None:
            require_custody()
        if _marker(access) and not rebuild:
            return
        if (
            rebuild
            and access.write(
                "UPDATE " + MARKER + " SET complete=0 WHERE singleton=1 AND format_version=1", {}
            )
            != 1
        ):
            raise OAuthResourceUseUnavailable
        for table in (CURRENT, BINDINGS):
            access.write("DELETE FROM " + table, {})
        if (
            access.write(
                "UPDATE " + GLOBAL + " SET last_event_id=NULL,last_sequence=0 WHERE singleton=1", {}
            )
            != 1
        ):
            raise OAuthResourceUseUnavailable
        last = None
        parameters = {"type_" + str(index): kind for index, kind in enumerate(RESOURCE_EVENT_TYPES)}
        after = 0
        while True:
            selected = access.read(
                _bound(
                    "SELECT * FROM events WHERE event_type IN ("
                    + ",".join(access.bind(key) for key in parameters)
                    + ") AND sequence>"
                    + access.bind("after_sequence")
                    + " ORDER BY sequence",
                    128,
                    dialect,
                ),
                dict(parameters, after_sequence=after),
                128,
            )
            for row in selected:
                event = access.event(row)
                after = event.sequence
                if not resource_event_candidate(event.event_type, event.payload):
                    continue
                if require_custody is not None:
                    require_custody()
                coordinate = resource_coordinate(event)
                if (row["oauth_use_kind"], row["oauth_use_identity"], row["oauth_use_present"]) != (
                    *coordinate,
                    1,
                ):
                    raise OAuthResourceUseUnavailable
                for change in _resource_changes(
                    access, event, _lineage(access, coordinate, through=event.sequence)
                ):
                    _persist(access, *change)
                last = event
            if len(selected) < 128:
                break
        if (
            access.write(
                "UPDATE "
                + GLOBAL
                + " SET last_event_id="
                + access.bind("last_id")
                + ",last_sequence="
                + access.bind("last_sequence")
                + " WHERE singleton=1",
                dict(
                    last_id=None if last is None else last.id,
                    last_sequence=0 if last is None else last.sequence,
                ),
            )
            != 1
        ):
            raise OAuthResourceUseUnavailable
        if require_custody is not None:
            require_custody()
        if (
            access.write(
                "UPDATE "
                + MARKER
                + " SET complete=1 WHERE singleton=1 AND format_version=1 AND complete=0",
                {},
            )
            != 1
        ):
            raise OAuthResourceUseUnavailable
