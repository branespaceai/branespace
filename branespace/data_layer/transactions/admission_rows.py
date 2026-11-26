"""Bounded canonical admission rows and fixed dependency acquisitions."""

from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from functools import lru_cache
from importlib import import_module

from branespace.data_layer.transactions.admission import (
    CurrentAdmissionEvidence,
    StorageReceiptEvidence,
    require_physical_schema,
    validate_current_admission,
)
from branespace.data_layer.transactions.schema_current import (
    compiled_manifest,
    require_schema_current,
)
from branespace.kernel.domain.substrate.branes import Brane, Relation, RelationParticipant
from branespace.kernel.domain.substrate.storage import (
    CORE_HISTORY_TRANSITION_EVENT,
    CoreHistoryTransition,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def visit_head_parts(dialect, reservation_time=None):
    """Two small dependency observations in the ordinary entry admission."""
    from branespace.kernel.domain.agents.sessions.deletion import RESTORED_DELETION_EVENT

    prefix = "[__core__]." if dialect == "sqlserver" else ""
    bind = (
        ":visit_exclusion_kind" if dialect in {"sqlite", "oracle"} else "%(visit_exclusion_kind)s"
    )
    dual = " FROM dual" if dialect == "oracle" else ""
    columns = (
        "v.identity_revision AS visit_identity_revision",
        "v.has_exclusions AS visit_has_exclusions",
    )
    parameters = {"visit_exclusion_kind": RESTORED_DELETION_EVENT}
    expiry = ""
    if reservation_time is not None:
        now = ":receipt_now" if dialect in {"sqlite", "oracle"} else "%(receipt_now)s"
        expiry = (
            f",CASE WHEN EXISTS (SELECT 1 FROM {prefix}command_idempotency WHERE expires_at<={now}) "
            "THEN 1 ELSE 0 END AS has_expired_receipt"
        )
        columns += ("v.has_expired_receipt AS visit_expired_receipt",)
        parameters["receipt_now"] = reservation_time
    return (
        (
            "visit_dependencies AS (SELECT (SELECT revision FROM "
            + prefix
            + "local_identity_fact_state WHERE singleton=1) AS identity_revision, CASE WHEN EXISTS (SELECT 1 FROM "
            + prefix
            + "core_history_deletion_exclusions) OR EXISTS (SELECT 1 FROM "
            + prefix
            + "events WHERE event_type="
            + bind
            + ") THEN 1 ELSE 0 END AS has_exclusions"
            + expiry
            + dual
            + ")",
        ),
        (
            "SELECT 'visit_dependencies' AS record_role,'1' AS record_key,0 AS record_position FROM visit_dependencies",
        ),
        columns,
        ("LEFT JOIN visit_dependencies v ON k.record_role='visit_dependencies'",),
        parameters,
    )


def visit_clock_program(session):
    """Use only a selected, already audited physical clock without another round trip."""
    from .fact_readers import installed_fact_components

    if session._expected_revision is None:
        return None
    dialect = type(session).__module__.split(".")[2]
    clock = installed_fact_components(dialect).clock
    lease = getattr(session._connection, "_lease", None)
    owner = None if lease is None else getattr(lease._owner, "_physical_profile_owner", None)
    if dialect == "postgresql":
        return clock
    if owner is None:
        return None
    if dialect == "sqlite" and getattr(owner, "_pins", (None, None))[1] is not None:
        return clock if clock.eligible(session._connection) else None
    if dialect == "oracle" and getattr(owner, "_lifecycle_profile", False):
        return clock if owner._physical_profile(session._connection) is True else None
    if dialect in {"mysql", "sqlserver"} and getattr(owner, "_revision", None) is not None:
        return clock if owner.clock_profile(session._connection) else None
    return None


@dataclass(frozen=True, slots=True)
class VisitInputs:
    clock: object
    runtime_cursor: object
    heads: bool = True
    profile_cursor: object = None
    optional_runtime: bool = False
    optional_profile: bool = False
    work_signal: bool = False
    reservation_time: str | None = None
    private: object | None = None
    worker: object | None = None
    selection_namespace: str | None = None
    tool_readback: object | None = None
    grant_heads: tuple = ()


def visit_parts(dialect, program):
    from .fact_readers import ClockComponents
    from .query_parts import preparation_frontier_part

    clock = program.clock if type(program) is VisitInputs else program
    reservation_time = program.reservation_time if type(program) is VisitInputs else None
    parts = (
        (visit_head_parts(dialect, reservation_time),)
        if type(program) is not VisitInputs or program.heads
        else ()
    )
    if type(clock) is ClockComponents:
        parts += (clock.parts(),)
    if type(program) is VisitInputs and program.private is not None:
        parts += (program.private.part,)
        if program.private.inputs is not None:
            parts += (program.private.inputs.part,)
        if program.private.route is not None:
            parts += (program.private.route[0],)
        if program.private.model_preset is not None:
            parts += (program.private.model_preset[1],)
    if type(program) is VisitInputs and program.selection_namespace is not None:
        from branespace.data_layer.agent_custody.context_journal.records import (
            selection_window_part,
        )

        parts += (selection_window_part(dialect, program.selection_namespace),)
    if type(program) is VisitInputs and program.worker is not None:
        parts += program.worker.parts
    if type(program) is VisitInputs and program.grant_heads:
        from .fact_readers import installed_fact_components
        from .grant_reads import grant_head_parts

        parts += grant_head_parts(installed_fact_components(dialect), program.grant_heads)
    if type(program) is VisitInputs and program.tool_readback is not None:
        from branespace.data_layer.agent_custody.tool_invocations.readback import readback_parts

        parts += readback_parts(dialect, program.tool_readback)
    if type(program) is VisitInputs and program.work_signal:
        from branespace.data_layer.agent_custody.availability.read import work_signal_part

        parts += (work_signal_part(dialect),)
    if type(program) is VisitInputs and program.runtime_cursor is not None:
        parts += (
            preparation_frontier_part(
                program.runtime_cursor,
                0,
                runtime_only=True,
                dialect=dialect,
                namespace="visit_runtime",
                full_event=True,
            ),
        )
    if type(program) is VisitInputs and program.profile_cursor is not None:
        parts += (
            preparation_frontier_part(
                program.profile_cursor,
                0,
                runtime_only=False,
                dialect=dialect,
                namespace="visit_profile",
                full_event=True,
            ),
        )
    return parts


def include_visit_parts(parts, dialect, program):
    for addition in visit_parts(dialect, program):
        parts = (
            *[(*left, *right) for left, right in zip(parts[:4], addition[:4], strict=True)],
            parts[4] | addition[4],
        )
    return parts


def with_visit_heads(observation, records, program):
    from .event_commands import read_stored_event
    from .fact_readers import ClockComponents
    from .query_parts import unchanged_preparation_frontiers

    visit_heads = receipt_expiry = None
    if type(program) is not VisitInputs or program.heads:
        heads = [row for row in records if row["record_role"] == "visit_dependencies"]
        if len(heads) != 1 or heads[0]["record_key"] != "1" or heads[0]["record_position"] != 0:
            raise CoreStorageUnavailable("The admitted visit has ambiguous dependency heads.")
        identity, exclusions = heads[0]["visit_identity_revision"], heads[0]["visit_has_exclusions"]
        if type(program) is VisitInputs and program.reservation_time is not None:
            expired = heads[0]["visit_expired_receipt"]
            if type(expired) is not int or expired not in (0, 1):
                raise CoreStorageUnavailable("Command receipt expiry evidence is invalid.")
            receipt_expiry = program.reservation_time, bool(expired)
        if type(exclusions) is not int or exclusions not in (0, 1):
            raise CoreStorageUnavailable("The admitted visit has invalid exclusion evidence.")
        if type(identity) is not int or not 0 <= identity < 2**63:
            identity = None  # The ordinary identity reader handles missing or malformed heads.
        visit_heads = identity, bool(exclusions)
    clock = None
    clock_program = program.clock if type(program) is VisitInputs else program
    if type(clock_program) is ClockComponents:
        selected = tuple(row for row in records if row["record_role"] == "committed_change")
        clock = (clock_program, clock_program.decode(selected))

    def checked(cursor, namespace, runtime_only, optional):
        if cursor is None:
            return None
        prefix = namespace + "_0_"
        found = tuple(row for row in records if row["record_role"] == prefix + "row")
        if unchanged_preparation_frontiers(
            ((cursor, runtime_only),), found, observation, namespace=namespace
        ):
            if found[0][prefix + "sequence"] is not None:
                try:
                    read_stored_event(
                        {
                            name: found[0][prefix + name]
                            for name in (
                                "id",
                                "sequence",
                                "source",
                                "event_type",
                                "actor_id",
                                "payload_json",
                                "created_at",
                            )
                        }
                    )
                except TypeError, ValueError:
                    if optional:
                        return None
                    raise
            return cursor
        return None

    runtime = profile = work_signal = private_session = model_preset = None
    worker_candidates = input_page = route_page = None
    selection_history = None
    if type(program) is VisitInputs:
        if program.private is not None:
            from branespace.data_layer.agent_custody.turns.private_visit import private_rows

            private_session = private_rows(program.private, records)
            if program.private.inputs is not None:
                from branespace.data_layer.agent_custody.inputs.input_visit import input_rows

                input_page = input_rows(program.private.inputs, records)
            if program.private.route is not None:
                route = [row for row in records if row["record_role"] == "ctx_route_attempt"]
                identity = program.private.request.routing_attempt_id
                if (
                    len(route) != 1
                    or route[0]["record_key"] != identity
                    or route[0]["record_position"] != 0
                ):
                    raise TransactionScopeError("The selected routing attempt was not acquired.")
                route_page = (
                    identity,
                    {key: route[0]["ra_" + key] for key in program.private.route[1]},
                )
            if program.private.model_preset is not None:
                selected = [row for row in records if row["record_role"] == "visit_model_preset"]
                if (
                    len(selected) != 1
                    or selected[0]["record_position"] != 0
                    or selected[0]["record_key"] != "1"
                ):
                    raise TransactionScopeError("The requested model preset could not be acquired.")
                fields, _ = program.private.model_preset
                model_preset = (
                    program.private.request.model_preset_id,
                    {key: selected[0]["mp_" + key] for key in fields},
                )
        if program.worker is not None:
            from branespace.data_layer.agent_custody.turns.worker_visit import worker_rows

            worker_candidates = worker_rows(program.worker, records)
        runtime = checked(program.runtime_cursor, "visit_runtime", True, program.optional_runtime)
        profile = checked(program.profile_cursor, "visit_profile", False, program.optional_profile)
        if program.selection_namespace is not None:
            from branespace.data_layer.agent_custody.context_journal.records import (
                selected_window_rows,
            )

            selection_history = program.selection_namespace, selected_window_rows(records)
        if program.work_signal:
            from branespace.data_layer.agent_custody.availability.read import work_signal_value

            work_signal = work_signal_value(records)
    grant_heads = ()
    if type(program) is VisitInputs and program.grant_heads:
        from .grant_reads import selected_grant_rows

        grant_heads = tuple(
            (grant, selected_grant_rows(records, index))
            for index, grant in enumerate(program.grant_heads)
        )
    tool_readback = None
    if type(program) is VisitInputs and program.tool_readback is not None:
        from branespace.data_layer.agent_custody.tool_invocations.readback import readback_groups

        tool_readback = readback_groups(records, program.tool_readback)
    return replace(
        observation,
        visit_heads=visit_heads,
        visit_clock=clock,
        visit_runtime=runtime,
        visit_profile=profile,
        work_signal=work_signal,
        receipt_expiry=receipt_expiry,
        private_session=private_session,
        model_preset=model_preset,
        selection_history=selection_history,
        tool_readback=tool_readback,
        grant_heads=grant_heads,
        worker_candidates=worker_candidates,
        input_rows=input_page,
        route_rows=route_page,
    )


def observed_visit_heads(reader, participant):
    """Lend entry rows to this exact original reader only at the same visibility cut."""
    from .phase import StorageObservationPhase

    phase = getattr(reader._transactions, "_storage_phase", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase.observation is None
        or phase._entry_visit is not phase.observation
        or phase.observation.visit_heads is None
    ):
        return None
    owner = getattr(phase.session, participant)
    if (
        type(reader) is not type(owner)
        or reader._connection is not phase.session._connection
        or owner._connection is not reader._connection
        or reader._transactions is not phase.session.transactions
        or owner._transactions is not reader._transactions
        or reader._transactions._connection is not reader._connection
    ):
        raise TransactionScopeError("Visit heads belong to another reader.")
    phase.require_scope(phase.scope)
    if phase.scope is not None and initial_writer_admission(phase) is None:
        return None
    return phase.observation.visit_heads


def history_interval(connection, first, last, *, dialect):
    """Check both endpoint events and a transition between them in one statement."""
    bind = (
        (lambda name: ":" + name)
        if dialect in {"sqlite", "oracle"}
        else (lambda name: f"%({name})s")
    )
    table = "[__core__].[events]" if dialect == "sqlserver" else "events"
    crossed = (
        f"CASE WHEN EXISTS (SELECT 1 FROM {table} WHERE event_type={bind('kind')} "
        f"AND sequence>{bind('first_seq')} AND sequence<={bind('last_seq')}) THEN 1 ELSE 0 END"
    )
    parameters = {"first_seq": first, "last_seq": last}
    if first == last:
        crossed = "0"
    else:
        parameters["kind"] = CORE_HISTORY_TRANSITION_EVENT
    sql = (
        f"SELECT (SELECT COUNT(*) FROM {table} WHERE sequence IN ({bind('first_seq')},{bind('last_seq')})) "
        f"AS total,{crossed} AS crossed" + (" FROM dual" if dialect == "oracle" else "")
    )
    if dialect in {"sqlite", "postgresql"}:
        with closing(connection.execute(sql, parameters)) as cursor:
            record = cursor.fetchone()
    else:
        record = import_module(f"branespace.data_layer.{dialect}.database.statements").row(
            connection, sql, parameters
        )
    if record is None or record["total"] != len({first, last}):
        raise CoreStorageUnavailable("Historical fact is unavailable.")
    return bool(record["crossed"])


_ROLES = frozenset(
    (
        "identity",
        "initialization",
        "anchor",
        "transition",
        "provider",
        "head",
        "cursor",
        "store_brane",
        "store_creation",
        "migration",
        "schema_current",
        "backup",
        "anchor_receipt",
        "anchor_brane",
        "anchor_creation",
        "anchor_relation",
        "anchor_participant",
        "anchor_count",
        "history_receipt",
        "history_brane",
        "history_creation",
        "history_relation",
        "history_participant",
        "history_count",
        "runtime_changed",
    )
)


@lru_cache(maxsize=128)
def _projection_grant_query(dialect, count):
    fields = (
        "caller_plugin_id",
        "capability_name",
        "risk_class",
        "authority_scope_schema_id",
        "authority_scope_digest",
    )
    bind = (
        (lambda name: ":" + name)
        if dialect in ("sqlite", "oracle")
        else (lambda name: "%(" + name + ")s")
    )
    if dialect in ("sqlite", "postgresql"):
        where = " OR ".join(
            "("
            + " AND ".join(
                field + "=" + bind(f"g{index}_{offset}") for offset, field in enumerate(fields)
            )
            + ")"
            for index in range(count)
        )
    else:
        where = "coordinate_key IN (" + ",".join(bind(f"g{index}") for index in range(count)) + ")"
    table = (
        "[__core__].scoped_permission_grants"
        if dialect == "sqlserver"
        else "scoped_permission_grants"
    )
    return "SELECT * FROM " + table + " WHERE " + where


def read_projected_grant_set(store, grants, *, dialect, decode, native_reader):
    """One fresh projection set with exactly the scalar getter's validation.

    Unlike current canonical grant sets this acquisition must expose projection
    drift to the original consumption validator, not turn it into a read error.
    The caller owns the snapshot/writer; nothing is retained between visits.
    """
    from dataclasses import asdict
    from importlib import import_module

    from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant

    if type(grants) is not tuple or any(
        type(grant) is not ScopedPermissionGrant for grant in grants
    ):
        raise ValueError("Scoped projection selectors are invalid.")
    if not native_reader:
        return tuple(store.get(**asdict(grant)) for grant in grants)
    coordinates = tuple(asdict(ScopedPermissionGrant(**asdict(grant))) for grant in grants)
    for coordinate in coordinates:
        coordinate["risk_class"] = coordinate["risk_class"].value
    fields = (
        "caller_plugin_id",
        "capability_name",
        "risk_class",
        "authority_scope_schema_id",
        "authority_scope_digest",
    )
    hashed = dialect not in ("sqlite", "postgresql")
    projection = (
        import_module(f"branespace.data_layer.{dialect}.governance.permissions.projection")
        if hashed
        else None
    )
    keys = tuple(
        projection.coordinate_key(value.values())
        if hashed
        else tuple(value[name] for name in fields)
        for value in coordinates
    )
    requested = dict(zip(keys, coordinates, strict=True))
    unique = tuple(requested)
    found = {}
    for offset in range(0, len(requested), 128):
        selected = unique[offset : offset + 128]
        values = (
            {f"g{index}": key for index, key in enumerate(selected)}
            if hashed
            else {
                f"g{index}_{column}": value
                for index, key in enumerate(selected)
                for column, value in enumerate(key)
            }
        )
        sql = _projection_grant_query(dialect, len(selected))
        if dialect in ("sqlite", "postgresql"):
            cursor = store._connection.execute(sql, values)
            try:
                rows = cursor.fetchall()
            finally:
                cursor.close()
        else:
            rows = import_module(f"branespace.data_layer.{dialect}.database.statements").rows(
                store._connection,
                sql,
                values,
            )
        for row in rows:
            key = row["coordinate_key"] if hashed else tuple(row[name] for name in fields)
            if key not in selected or key in found:
                raise ValueError("Scoped projection set contains contradictory coordinates.")
            if hashed:
                store._rows.validate(row, requested[key])
            found[key] = decode(row)
    return tuple(found.get(key) for key in keys)


def read_current_grant_set(store, grants, *, dialect, native_reader=True):
    """Fresh exact grant heads and needed payloads, under the native snapshot.

    Every selector gets its original decoder and protected invalidation head.
    No grant decision is retained. Chunking bounds SQL size, not the caller's
    grant set; the native caller keeps one snapshot across every chunk.
    """
    from dataclasses import asdict

    from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant

    if (
        type(grants) is not tuple
        or any(type(grant) is not ScopedPermissionGrant for grant in grants)
        or len(set(grants)) != len(grants)
    ):
        raise ValueError("Scoped grant selectors are invalid.")
    for grant in grants:
        grant.__post_init__()
    if not grants:
        return ()
    if not native_reader:
        return tuple(store.get_current_with_event_revision(**asdict(grant)) for grant in grants)
    from branespace.data_layer.agent_custody.tool_invocations.pending_inputs import grant_set_inputs

    supplied = grant_set_inputs(store, grants, dialect=dialect)
    if supplied is not NotImplemented:
        return supplied
    from branespace.data_layer.transactions.observations import fixed_writer_reads_excluded
    from branespace.data_layer.transactions.phase import (
        StorageObservationPhase,
    )

    def acquire():
        return _acquire_current_grant_set(store, grants, dialect=dialect)

    phase = getattr(store._transactions, "_storage_phase", None)
    if type(phase) is StorageObservationPhase:
        if phase.scope is None or fixed_writer_reads_excluded(phase.session):
            # Different overlapping tuples share each selector's raw facts;
            # missing selectors still arrive together in one native cut.
            return read_observed_set(
                store,
                participant="scoped_permissions",
                keys=grants,
                read=lambda missing: _acquire_current_grant_set(store, missing, dialect=dialect),
            )
        return read_observed_record(
            store,
            participant="scoped_permissions",
            key=("current_grant_set", dialect, grants),
            read=acquire,
        )
    return acquire()


def initial_writer_admission(phase):
    """Lend entry admission only while its protected writer is still unchanged."""
    from branespace.data_layer.transactions.observations import fixed_writer_reads_excluded

    if phase._accepted != phase._initial or not fixed_writer_reads_excluded(phase.session):
        return None
    transactions = phase.session.transactions
    original = phase.read_checkpoint(phase.scope)
    if (
        type(transactions).__module__ != "branespace.data_layer.sqlite.transactions.unit_of_work"
        and phase_record_observations(phase) is not phase._read_records
    ):
        original = phase.checkpoint(phase.scope)
    if phase._write_epoch or original != phase._initial:
        return None
    if (
        type(transactions).__module__ == "branespace.data_layer.oracle.transactions.unit_of_work"
        and not transactions._writer_change_tracking()
    ):
        return None
    phase.require_read_unchanged(phase.scope, original)
    return phase.observation


def refresh_local_checkpoint(phase):
    """Observe SQLite activity; selected guarded owners need no SQL.

    Native network adapters retain their explicit callback/write boundaries.
    SQLite exposes rollback-resistant local activity. Ordinary unguarded owners
    retain their original fresh witness, including its schema-version read.
    """
    transactions = phase.session.transactions
    if (
        phase._record_checkpoint is None
        or type(transactions).__module__ != "branespace.data_layer.sqlite.transactions.unit_of_work"
    ):
        return
    try:
        value = phase._observe()
    except BaseException:
        phase._record_checkpoint = None
        phase._read_records.invalidate()
        raise
    if value is None:
        phase._record_checkpoint = None
        phase._read_records.invalidate()
        raise TransactionScopeError("The local storage mutation witness is unavailable.")
    if value != phase._record_checkpoint:
        phase._record_checkpoint = value
        phase._visit_epoch += 1
        phase._read_records.clear()


def invalidate_phase_records(transactions):
    """Forget a known fragment's reads without acknowledging any of its writes."""
    from .phase import StorageObservationPhase

    phase = getattr(transactions, "_storage_phase", None)
    if type(phase) is StorageObservationPhase:
        phase.require_scope(phase.scope)
        phase._write_epoch += 1
        phase._visit_epoch += 1
        phase._read_records.clear()


def writer_clock_observation(session, scope, components, checkpoint):
    """Identify one freshly checked native cut that excludes every other writer."""
    from branespace.data_layer.transactions.observations import fixed_writer_reads_excluded
    from branespace.data_layer.transactions.phase import StorageObservationPhase
    from branespace.kernel.ports.substrate.transactions import TransactionScopeError

    if checkpoint is None:
        return None
    transactions, connection = session.transactions, session._connection
    phase = transactions._storage_phase
    if type(phase) is not StorageObservationPhase:
        return None  # Standalone and closed-command writers keep their fresh path.
    if (
        phase.session is not session
        or phase.scope is not scope
        or scope is None
        or transactions._scope is not scope
        or transactions._connection is not connection
        or type(checkpoint) is not tuple
        or len(checkpoint) != 2
        or checkpoint[0] is not phase
        or checkpoint[1] is None
        or checkpoint[1] != phase._record_checkpoint
    ):
        raise TransactionScopeError("Writer clock differs from its current native observation.")
    phase.require_scope(scope)
    if not fixed_writer_reads_excluded(session):
        return None
    return phase, (
        session,
        connection,
        transactions,
        scope,
        phase.clock_segment(),
        checkpoint,
        components,
        components.clock,
        components.read,
    )


def _acquire_current_grant_set(store, grants, *, dialect):
    from branespace.data_layer.transactions.fact_readers import (
        _snapshot_bound,
        installed_fact_components,
    )
    from branespace.data_layer.transactions.grant_reads import (
        admitted_grants,
        decode_grant,
        grant_parts,
        selected_grant_rows,
    )
    from branespace.data_layer.transactions.query_parts import statement

    binding = _snapshot_bound(store)
    scope, components = (None, installed_fact_components(dialect)) if binding is None else binding
    if components.dialect != dialect:
        raise ValueError("Scoped grant acquisition changed its native owner.")
    from branespace.data_layer.agent_custody.tool_invocations.readback import entry_grants

    admitted = entry_grants(store, grants, components, scope)
    if admitted is not NotImplemented:
        return admitted
    result = admitted_grants(store, grants, scope, components)
    missing = tuple(grant for grant in grants if grant not in result)
    for offset in range(0, len(missing), 8):
        selectors = missing[offset : offset + 8]
        known = tuple(None if scope is None else scope.known(grant) for grant in selectors)
        parts = grant_parts(components, selectors, protected=scope is not None, known=known)
        sql, values = statement(parts, dialect=dialect, maximum_rows=24)
        rows = components.read(store._connection, sql, values)
        if len(rows) > 24:
            raise ValueError("Scoped grant acquisition exceeds its row bound.")
        count = 0
        for index, (grant, retained) in enumerate(zip(selectors, known, strict=True)):
            selected = selected_grant_rows(rows, index)
            count += len(selected)
            result[grant] = decode_grant(selected, grant, components, scope=scope, known=retained)
        if count != len(rows):
            raise ValueError("Scoped grant acquisition returned unrequested evidence.")
    return tuple(result[grant] for grant in grants)


def read_current_preparation_frontier(
    connection,
    *,
    dialect,
    cursor,
    runtime_only,
    expected_store_id=None,
    expected_identity=None,
    expected_revision=None,
    expected_history=None,
    observation=None,
    reader=None,
):
    """Share one acquisition inside the exact stage; callbacks retire it."""
    from branespace.data_layer.transactions.phase import read_observed_record

    options = dict(
        dialect=dialect,
        cursor=cursor,
        runtime_only=runtime_only,
        expected_store_id=expected_store_id,
        expected_identity=expected_identity,
        expected_revision=expected_revision,
        expected_history=expected_history,
        observation=observation,
        reader=reader,
    )

    def acquire():
        return _acquire_current_preparation_frontier(connection, **options)

    if reader is None:
        return acquire()
    result = read_observed_record(
        reader,
        participant="preparation_changes",
        key=(
            "frontier",
            cursor,
            runtime_only,
            expected_store_id,
            expected_identity,
            expected_revision,
            expected_history,
            observation,
        ),
        read=acquire,
    )
    phase = getattr(getattr(reader, "_transactions", None), "_storage_phase", None)
    session = getattr(phase, "session", None)
    retention = getattr(session, "_fact_retention_scope", None)
    if (
        result[1] is not None
        and retention is not None
        and session.preparation_changes is reader
        and retention.namespace.history == result[0].history
    ):
        retention.select_frontier(cursor, runtime_only)
    return result


def _acquire_current_preparation_frontier(
    connection,
    *,
    dialect,
    cursor,
    runtime_only,
    expected_store_id=None,
    expected_identity=None,
    expected_revision=None,
    expected_history=None,
    observation=None,
    reader=None,
):
    """Prove an empty relevant suffix within the caller's native observation.

    Ordinary Run events may advance the head without changing configuration.
    Both the old cursor's complete coordinates and the relevant suffix are
    checked together with current storage admission. A serialized writer may
    also consume its own pending events; that result stays provisional.
    A nonempty or inconsistent suffix returns no shortcut; the original reader
    still validates payloads, invalidations, overflow and cursor replacement.
    """
    from branespace.data_layer.transactions.fact_readers import (
        MAX_FACT_ROWS,
        installed_fact_components,
    )
    from branespace.data_layer.transactions.query_parts import (
        admitted_records,
        preparation_frontier_part,
        statement,
        unchanged_preparation_frontiers,
    )
    from branespace.kernel.domain.extensions.preparation_changes import (
        ProfilePreparationChangeCursor,
        ProfilePreparationChanges,
    )

    if (
        type(cursor) is not ProfilePreparationChangeCursor
        or type(runtime_only) is not bool
        or type(cursor.sequence) is not int
        or not 0 <= cursor.sequence < 2**63
    ):
        raise ValueError("Preparation frontier selectors are invalid.")
    components = installed_fact_components(dialect)
    frontier = preparation_frontier_part(
        cursor,
        0,
        runtime_only=runtime_only,
        dialect=dialect,
        namespace="confirmed_preparation",
    )
    decode = dict(
        expected_identity=expected_identity,
        expected_revision=expected_revision,
        expected_history=expected_history,
        cursor=None,
    )
    if dialect != "sqlite":
        decode["expected_store_id"] = expected_store_id
    from branespace.data_layer.agent_custody.tool_invocations.pending_inputs import frontier_inputs

    supplied = frontier_inputs(reader, cursor, runtime_only, decode)
    if supplied is not NotImplemented:
        observation, evidence = supplied
        require_physical_schema(connection, observation)
    elif observation is not None:
        # This exact immutable cut or unchanged protected writer admitted it.
        if observation.cursor == cursor:
            return observation, ProfilePreparationChanges(cursor, frozenset(), False, None)
        phase = None if reader is None else getattr(reader._transactions, "_storage_phase", None)
        initial = getattr(phase, "_runtime_cursor", None)
        if getattr(phase, "_entry_visit", None) is observation and (
            observation.visit_profile == cursor
            or runtime_only
            and (
                observation.visit_runtime == cursor
                or initial is not None
                and phase.scope is None
                and initial[0] is reader
                and initial[1] is observation
                and initial[2] == cursor
            )
        ):
            return observation, ProfilePreparationChanges(
                observation.cursor, frozenset(), False, None
            )
        sql, values = statement((frontier,), dialect=dialect, maximum_rows=1)
        evidence = components.read(connection, sql, values)
    else:
        rows = admitted_records(
            components,
            history=expected_history,
            parts=(frontier,),
            read=lambda sql, values: components.read(connection, sql, values),
            maximum_rows=MAX_FACT_ROWS,
        )
        observation = components.storage_decode(rows, **decode)
        require_physical_schema(connection, observation)
        evidence = tuple(
            row for row in rows if row["record_role"].startswith("confirmed_preparation_")
        )
    unchanged = unchanged_preparation_frontiers(
        ((cursor, runtime_only),),
        evidence,
        observation,
        namespace="confirmed_preparation",
    )
    return observation, (
        ProfilePreparationChanges(observation.cursor, frozenset(), False, None)
        if unchanged
        else None
    )


def decode_current_admission_rows(
    records,
    *,
    decode_event,
    migrations,
    migration_digest,
    expected_store_id=None,
    expected_identity=None,
    expected_revision=None,
    expected_history=None,
    cursor=None,
    schema_manifest=None,
):
    """Native SQL supplies exact keys and their unmodified canonical payloads."""
    try:
        groups = {}
        for record in records:
            role = record["record_role"]
            if not role.startswith("storage_"):
                continue
            role = role.removeprefix("storage_")
            if role not in _ROLES:
                raise ValueError
            value = {
                key.removeprefix("storage_"): val
                for key, val in record.items()
                if key.startswith("storage_")
            }
            value["scalar_value"] = record["record_position"]
            groups.setdefault(role, []).append(value)

        def one(role, prefix=None):
            values = groups.get(role, ())
            if len(values) != 1:
                raise ValueError
            record = values[0]
            if prefix is None:
                return record
            return {
                key[len(prefix) :]: value for key, value in record.items() if key.startswith(prefix)
            }

        def event(role):
            values = groups.get(role, ())
            if not values:
                return None
            return decode_event(one(role, "e_"))

        def brane(role):
            value = one(role, "b_")
            return None if value["id"] is None else Brane(**value)

        def receipt(kind):
            if kind + "_receipt" not in groups:
                return None
            value = one(kind + "_relation", "r_")
            participants = tuple(
                RelationParticipant(
                    **{key[2:]: val for key, val in record.items() if key.startswith("p_")}
                )
                for record in sorted(
                    groups.get(kind + "_participant", ()), key=lambda record: record["p_position"]
                )
            )
            relation = None if value["id"] is None else Relation(**value, participants=participants)
            return StorageReceiptEvidence(
                one(kind + "_receipt", "receipt_"),
                brane(kind + "_brane"),
                event(kind + "_creation"),
                relation,
                int(one(kind + "_count")["scalar_value"]),
            )

        header = one("identity", "h_")
        if header.pop("singleton") != 1:
            raise ValueError
        source_event_id = header.pop("source_event_id")
        identity = CoreStoreIdentity(**header)
        initialization = event("initialization")
        if initialization is None or initialization.id != source_event_id:
            raise ValueError
        if expected_store_id is not None and identity.store_id != expected_store_id:
            raise ValueError
        provider = event("provider")
        manifest = compiled_manifest(migrations) if schema_manifest is None else schema_manifest
        schema = one("schema_current", "sc_")
        require_schema_current(
            schema,
            one("migration", "m_"),
            manifest=manifest,
            identity=identity,
            initialization=initialization,
            provider=provider,
        )
        if provider is not None and expected_revision is not None:
            actual_digest = (
                CoreHistoryTransition.from_payload(provider.payload).recovery.migration_digest
                if provider.event_type == CORE_HISTORY_TRANSITION_EVENT
                else provider.payload["migration_digest"]
            )
            if actual_digest != migration_digest:
                raise ValueError
        head = event("head")
        facts = CurrentAdmissionEvidence(
            identity,
            initialization,
            brane("store_brane"),
            event("store_creation"),
            tuple(
                sorted(
                    (
                        decode_event(
                            {
                                key[2:]: value
                                for key, value in record.items()
                                if key.startswith("e_")
                            }
                        )
                        for record in groups.get("anchor", ())
                    ),
                    key=lambda value: value.sequence,
                    reverse=True,
                )
            ),
            tuple(
                sorted(
                    (
                        decode_event(
                            {
                                key[2:]: value
                                for key, value in record.items()
                                if key.startswith("e_")
                            }
                        )
                        for record in groups.get("transition", ())
                    ),
                    key=lambda value: value.sequence,
                    reverse=True,
                )
            ),
            receipt("anchor"),
            receipt("history"),
            event("backup"),
            provider,
            (head.sequence, head.id, head.event_type, head.source),
            event("cursor"),
            bool(one("runtime_changed")["scalar_value"]),
        )
        return validate_current_admission(
            facts,
            expected_identity=expected_identity,
            expected_revision=expected_revision,
            expected_history=expected_history,
            cursor=cursor,
            schema_revision=schema["revision"],
        )
    except ValueError, TypeError, KeyError, AttributeError:
        raise CoreStorageUnavailable("Current storage evidence is unavailable.") from None


def read_observed_record(reader, *, participant, key, read, related=None):
    """Share raw facts within one unchanged segment of an admitted stage.

    Native mutation checks remain at the phase's acquisition, participant and
    release boundaries. Calling them again for every getter would turn a cache
    hit into another database round trip. Writer fragments and callback
    mutations invalidate the segment; unchanged checkpoints retain raw facts.
    Subsequent phases start empty and boundary authority is still read fresh.
    """
    observations = _record_observations(reader, participant)
    if observations is None:
        return read()
    return observations.read(
        (participant, key),
        read,
        related=None
        if related is None
        else lambda value: {(participant, child): fact for child, fact in related(value).items()},
    )


def read_observed_set(reader, *, participant, keys, read):
    """Compose overlapping sets from raw records in the same protected cut."""
    observations = _record_observations(reader, participant)
    if observations is None:
        return read(keys)
    return observations.read_many(
        tuple((participant, key) for key in keys),
        lambda missing: read(tuple(key for _, key in missing)),
    )


def _record_observations(reader, participant):
    from branespace.data_layer.transactions.phase import StorageObservationPhase
    from branespace.kernel.ports.substrate.transactions import TransactionScopeError

    transactions = reader._transactions
    phase = getattr(transactions, "_storage_phase", None)
    if phase is None:
        return None
    if type(phase) is not StorageObservationPhase:
        raise TransactionScopeError("Record observation has no valid storage owner.")
    registered = getattr(phase.session, participant, None)
    if (
        type(registered) is not type(reader)
        or registered._transactions is not transactions
        or registered._connection is not reader._connection
        or phase.session.transactions is not transactions
        or phase.session._connection is not reader._connection
        or transactions._connection is not reader._connection
    ):
        raise TransactionScopeError("Record observation belongs to another storage owner.")
    phase.require_scope(phase.scope)
    return phase_record_observations(phase)


def phase_record_observations(phase):
    """Use a fixed reader loan or a guarded SQLite writer's live local stamp."""
    from .observations import TransactionObservations, fixed_writer_reads_excluded
    from .phase import _active_command_owner

    if phase._repository_write_depth:
        return None
    transactions = phase.session.transactions
    if phase.scope is None or _active_command_owner(phase) is not None:
        return phase._read_records
    fixed = getattr(phase, "_fixed_graph_records", None)
    if fixed is not None:
        if fixed is not phase._read_records or fixed is not transactions.observations:
            raise TransactionScopeError("Fixed graph records changed their native owner.")
        return fixed
    if getattr(transactions, "_scope", None) is not phase.scope or not fixed_writer_reads_excluded(
        phase.session
    ):
        return None
    from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

    if (
        type(transactions) is SQLiteUnitOfWork
        and transactions._storage_phase is phase
        and transactions._phase_guard is not None
        and transactions._phase_guard_active
    ):
        return phase._read_records
    records = transactions.observations
    witness, native = getattr(records, "_witness", None), transactions._observation_witness
    if (
        type(records) is not TransactionObservations
        or getattr(witness, "__self__", None) is not transactions
        or getattr(witness, "__func__", None) is not getattr(native, "__func__", None)
    ):
        return None
    return records


@contextmanager
def repository_write(store, scope, *, history_unchanged=False, prompt_unchanged=()):
    """Acknowledge only a fixed adapter operation's successful writes.

    Check for prior unowned changes before entering its savepoint. A failed
    operation cannot erase mutation evidence even if its savepoint rolls back.
    This boundary never encloses callbacks; ordinary transactions stay unchanged.
    """
    from .observations import _PROMPT_INTERVAL_HANDOFF_METHODS, _PromptWriteInterval
    from .phase import StorageObservationPhase

    transactions = store._transactions
    tracked = (
        None if transactions is None else getattr(transactions, "_prompt_write_interval", None)
    )
    phase = None if transactions is None else transactions._storage_phase
    fixed = (
        type(phase) is StorageObservationPhase
        and type(tracked) is _PromptWriteInterval
        and tracked.transactions is transactions
        and tracked.scope is scope
        and tracked.session is phase.session
        and getattr(store, "_connection", None) is transactions._connection
    )

    def original_interval():
        return all(
            getattr(getattr(tracked, name), "__func__", None) is method
            and getattr(getattr(tracked, name), "__self__", None) is tracked
            for name, method in _PROMPT_INTERVAL_HANDOFF_METHODS
        )

    fixed = fixed and original_interval()
    checked = completed = None
    if phase is not None:
        phase.require_scope(scope)
        checked = phase.finish()
        if type(phase) is StorageObservationPhase:
            invalidate_phase_records(transactions)
            phase._repository_write_depth += 1
    if tracked is not None:
        domains = frozenset(prompt_unchanged) | ({"history"} if history_unchanged else set())
        options = {"_checked": checked} if fixed and checked is not None else {}
        tracked.enter(tracked.command_domains(store, domains), **options)
    try:
        yield
    except BaseException:
        if tracked is not None:
            tracked.safe = False
        raise
    finally:
        if type(phase) is StorageObservationPhase:
            phase._repository_write_depth -= 1
            # A failed savepoint fragment also ends the read segment. Its DML
            # witness remains unacknowledged and the next native check rejects.
            invalidate_phase_records(transactions)
        if tracked is not None:
            completed = tracked.leave()
    if phase is not None:
        if fixed and completed is not None and original_interval():
            phase.accept_owned_writes(scope, _checked=completed)
        else:
            transactions.accept_phase_owned_writes(scope)
