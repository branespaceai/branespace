"""Bounded canonical admission rows and fixed dependency acquisitions."""

from contextlib import contextmanager

from branespace.data_layer.transactions.admission import (
    CurrentAdmissionEvidence,
    StorageReceiptEvidence,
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
            return read_observed_set(store, participant="scoped_permissions", keys=grants,
                read=lambda missing: _acquire_current_grant_set(store, missing, dialect=dialect))
        return read_observed_record(store, participant="scoped_permissions",
                                    key=("current_grant_set", dialect, grants), read=acquire)
    return acquire()


def initial_writer_admission(phase):
    """Lend entry admission only while its protected writer is still unchanged."""
    from branespace.data_layer.transactions.observations import fixed_writer_reads_excluded

    if phase._accepted != phase._initial or not fixed_writer_reads_excluded(phase.session):
        return None
    original = phase.checkpoint(phase.scope)
    if original != phase._initial:
        return None
    transactions = phase.session.transactions
    if (type(transactions).__module__ == "branespace.data_layer.oracle.transactions.unit_of_work"
            and not transactions._writer_change_tracking()):
        return None
    phase.require_unchanged(phase.scope, original)
    return phase.observation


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
    if (phase.session is not session or phase.scope is not scope or scope is None or transactions._scope is not scope
            or transactions._connection is not connection or type(checkpoint) is not tuple
            or len(checkpoint) != 2 or checkpoint[0] is not phase or checkpoint[1] is None
            or checkpoint[1] != phase._record_checkpoint):
        raise TransactionScopeError("Writer clock differs from its current native observation.")
    phase.require_scope(scope)
    if not fixed_writer_reads_excluded(session):
        return None
    return phase, (session, connection, transactions, scope, checkpoint,
                   components, components.clock, components.read)


def _acquire_current_grant_set(store, grants, *, dialect):
    from branespace.data_layer.transactions.fact_readers import (
        _authority_rename,
        _snapshot_bound,
        decode_heads,
        grant_value,
        installed_fact_components,
    )
    from branespace.data_layer.transactions.query_parts import statement
    binding = _snapshot_bound(store)
    scope, components = (None, installed_fact_components(dialect)) if binding is None else binding
    if components.dialect != dialect:
        raise ValueError("Scoped grant acquisition changed its native owner.")
    result = []
    for offset in range(0, len(grants), 8):
        selectors = grants[offset : offset + 8]
        known = tuple(None if scope is None else scope.known(grant) for grant in selectors)
        parts = []
        for index, (grant, retained) in enumerate(zip(selectors, known, strict=True)):
            prefix = f"authority_grant_{index}_"
            raw = [] if scope is None else [components.head_parts(grant=grant)]
            raw.append(
                components.grants.current_grant_query_parts(
                    grant,
                    known_head=None
                    if scope is None
                    else (-1, -1)
                    if retained is None
                    else retained.head,
                )
            )
            for part in raw:
                part = (
                    part[0],
                    [
                        key.replace(
                            "SELECT 'operation_grant','1',NULL",
                            "SELECT 'operation_grant' AS record_role,'1' AS record_key,NULL AS record_position",
                        )
                        for key in part[1]
                    ],
                    *part[2:],
                )
                part = _authority_rename(part, "retention_", prefix + "retention_")
                parts.append(_authority_rename(part, "operation_", prefix))
        sql, values = statement(parts, dialect=dialect, maximum_rows=24)
        rows = components.read(store._connection, sql, values)
        if len(rows) > 24:
            raise ValueError("Scoped grant acquisition exceeds its row bound.")
        remaining = set(range(len(rows)))
        for index, (grant, retained) in enumerate(zip(selectors, known, strict=True)):
            prefix = f"authority_grant_{index}_"
            selected = []
            for ordinal, row in enumerate(rows):
                if row["record_role"].startswith(prefix):
                    remaining.remove(ordinal)
                    value = {
                        key.removeprefix(prefix): item
                        for key, item in row.items()
                        if key.startswith(prefix)
                    }
                    value.update((key, row[key]) for key in ("record_key", "record_position"))
                    role = row["record_role"].removeprefix(prefix)
                    value["record_role"] = (
                        role if role.startswith("retention_") else "operation_" + role
                    )
                    # Original grant payload columns use operation_grant_*.
                    value = {
                        (
                            key
                            if key.startswith("retention_") or key.startswith("record_")
                            else "operation_" + key
                        ): item
                        for key, item in value.items()
                    }
                    selected.append(value)
            heads = tuple(row for row in selected if row["record_role"].startswith("retention_"))
            payload = tuple(
                row for row in selected if not row["record_role"].startswith("retention_")
            )
            if scope is None:
                result.append(components.grants.decode_current_grant_records(payload, grant))
            else:
                _, head = decode_heads(heads, grant=grant)
                result.append(
                    grant_value(
                        scope,
                        grant,
                        head,
                        retained,
                        payload,
                        components.grants.decode_current_grant_records,
                    )
                )
        if remaining:
            raise ValueError("Scoped grant acquisition returned unrequested evidence.")
    return tuple(result)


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
    return read_observed_record(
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
    elif observation is not None:
        # This exact immutable cut or unchanged protected writer admitted it.
        if observation.cursor == cursor:
            return observation, ProfilePreparationChanges(cursor, frozenset(), False, None)
        sql, values = statement((frontier,), dialect=dialect, maximum_rows=1)
        evidence = components.read(connection, sql, values)
    elif components.storage_acquire is not None:
        # Oracle retains its native bounded locator/payload plan and snapshot.
        # Equal complete heads need no further suffix query on that engine.
        rows = components.storage_acquire(
            read=lambda sql, values: components.read(connection, sql, values),
            expected_history=expected_history,
            cursor=None,
        )
        observation = components.storage_decode(rows, **decode)
        if observation.cursor == cursor:
            return observation, ProfilePreparationChanges(
                observation.cursor, frozenset(), False, None
            )
        sql, values = statement((frontier,), dialect=dialect, maximum_rows=1)
        evidence = components.read(connection, sql, values)
    else:
        sql, values = statement(
            (components.storage_parts(expected_history=expected_history, cursor=None), frontier),
            dialect=dialect,
            maximum_rows=MAX_FACT_ROWS,
        )
        rows = components.read(connection, sql, values)
        observation = components.storage_decode(rows, **decode)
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
        require_schema_current(
            one("schema_current", "sc_"),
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
    return observations.read((participant, key), read, related=None if related is None else
        lambda value: {(participant, child): fact for child, fact in related(value).items()})


def read_observed_set(reader, *, participant, keys, read):
    """Compose overlapping sets from raw records in the same protected cut."""
    observations = _record_observations(reader, participant)
    if observations is None:
        return read(keys)
    return observations.read_many(tuple((participant, key) for key in keys),
                                  lambda missing: read(tuple(key for _, key in missing)))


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
    if phase._repository_write_depth:
        return None
    return phase._read_records


@contextmanager
def repository_write(store, scope, *, history_unchanged=False, prompt_unchanged=()):
    """Acknowledge only a fixed adapter operation's successful writes.

    Check for prior unowned changes before entering its savepoint. A failed
    operation cannot erase mutation evidence even if its savepoint rolls back.
    This boundary never encloses callbacks; ordinary transactions stay unchanged.
    """
    from .phase import StorageObservationPhase

    transactions = store._transactions
    tracked = None if transactions is None else getattr(transactions, "_prompt_write_interval", None)
    phase = None if transactions is None else transactions._storage_phase
    if phase is not None:
        phase.require_scope(scope)
        phase.finish()
        if type(phase) is StorageObservationPhase:
            phase._read_records.clear()
            phase._repository_write_depth += 1
    if tracked is not None:
        domains = frozenset(prompt_unchanged) | ({"history"} if history_unchanged else set())
        tracked.enter(tracked.command_domains(store, domains))
    try:
        yield
    except BaseException:
        if tracked is not None:
            tracked.safe = False
        raise
    finally:
        if type(phase) is StorageObservationPhase:
            phase._repository_write_depth -= 1
            phase._read_records.clear()
        if tracked is not None:
            tracked.leave()
    if phase is not None:
        transactions.accept_phase_owned_writes(scope)
