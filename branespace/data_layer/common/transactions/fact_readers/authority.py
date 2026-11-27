"""Acquire the runtime, grant and preparation facts for one current authority read."""

from branespace.data_layer.common.transactions.admission import (
    closed_fact_session,
    require_physical_schema,
)
from branespace.data_layer.common.transactions.query_parts import (
    _authority_rename,
    _authority_settings_decode,
    _authority_settings_parts,
    admitted_records,
    statement,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def acquire_runtime_authority(session, request, *, dialect, scope=None):
    """Finite authority records joined inside a concrete owner's existing snapshot.

    No policy or caller callback runs here. Each exact original publication
    cursor is checked; current ACTIVE regrants retain the existing grant owner's
    semantics. Concrete owners release custody before exposing these facts.
    """
    from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest

    if type(request) is not RuntimeAuthorityRequest:
        raise ValueError("Runtime authority requires exact selectors.")
    session.require_coherent_read()
    session._require_read_participants()
    session.require_observed_history(request.history)
    result = _runtime_authority_records(session, request, dialect=dialect, scope=scope)
    session.require_coherent_read()
    session._require_read_participants()
    return result


def scoped_grant_components(store, dialect):
    from branespace.data_layer.common.transactions.canonical_commands import (
        command_implementations_current,
    )

    from . import fixed_fact_program, installed_fact_components

    phase = store._transactions._storage_phase
    grants = phase.session.scoped_permissions
    components = installed_fact_components(dialect)
    if (
        type(grants) is components.pair_readers[1]
        and grants._connection is store._connection
        and grants._transactions is store._transactions
        and fixed_fact_program(components)
        and command_implementations_current((), participants=(grants,))
    ):
        return components
    return None


def scoped_grant_parts(selectors, components):
    """The exact projection and canonical event for each named grant."""
    parts = []
    for index, selector in enumerate(selectors):
        raw = components.grants.current_grant_query_parts(selector)
        # Some original grant owners use positional SELECT aliases. The composed
        # owner plans require these fixed semantic names explicitly.
        raw = (
            raw[0],
            [
                key.replace(
                    "SELECT 'operation_grant','1',NULL",
                    "SELECT 'operation_grant' AS record_role,'1' AS record_key,NULL AS record_position",
                )
                for key in raw[1]
            ],
            *raw[2:],
        )
        parts.append(_authority_rename(raw, "operation_", f"authority_grant_{index}_"))
    return tuple(parts)


def decode_scoped_grants(selectors, grouped, components):
    from branespace.kernel.ports.governance.authority_storage import RuntimeScopedGrantFacts

    grants = []
    for index, selector in enumerate(selectors):
        prefix = f"authority_grant_{index}_"
        rows = grouped.pop(prefix + "grant", [])
        canonical = [
            {
                key.replace(prefix, "operation_", 1): value
                for key, value in row.items()
                if key.startswith(prefix) or key.startswith("record_")
            }
            for row in rows
        ]
        for row in canonical:
            row["record_role"] = "operation_grant"
        record, revision = components.grants.decode_current_grant_records(
            tuple(canonical), selector
        )
        grants.append(RuntimeScopedGrantFacts(selector, record, revision))
    return tuple(grants)


def runtime_authority_payload_parts(request, *, components):
    """Compile only the existing finite raw authority owners, without native I/O."""
    from branespace.data_layer.common.authorization_journal.resource import permissions
    from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest

    if type(request) is not RuntimeAuthorityRequest:
        raise ValueError("Runtime authority requires exact selectors.")
    request.__post_init__()
    dialect = components.dialect
    parts = []
    if request.include_identity:
        parts.append(components.identity_parts())
    parts.extend(scoped_grant_parts(request.scoped_grants, components))
    for index, plugin_id in enumerate(request.settings_plugin_ids):
        parts.append(_authority_settings_parts(plugin_id, index, dialect=dialect))
    if request.permission_request is not None:
        selected = request.permission_request
        bind = (
            (lambda name: ":" + name)
            if dialect in ("sqlite", "oracle")
            else (lambda name: "%(" + name + ")s")
        )
        parts.append(
            permissions.query_parts(
                selected.caller_plugin_id, selected.capability_name, bind=bind, dialect=dialect
            )
        )
    if dialect == "postgresql":
        # A payload-only chunk can start with several NULL scalar positions
        # before an ordinary-grant ordinal. PostgreSQL otherwise resolves the
        # early UNION to text, then refuses its later bigint participant.
        parts = [
            (
                part[0],
                [
                    key.replace(
                        "NULL AS record_position", "CAST(NULL AS bigint) AS record_position"
                    )
                    for key in part[1]
                ],
                *part[2:],
            )
            for part in parts
        ]
    return tuple(parts)


def decode_runtime_authority_records(
    request,
    records,
    observations,
    *,
    components,
    permission_store=None,
):
    """Decode raw rows plus already checked admission evidence; no native calls.

    Concrete acquisitions retain the same original-cursor admission decoder and
    coherent native boundary. This function supplies no admission or verdict.
    """
    from branespace.data_layer.common.authorization_journal.resource import permissions
    from branespace.data_layer.common.transactions.admission import CurrentStorageObservation
    from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChanges
    from branespace.kernel.ports.governance.authority_storage import (
        RuntimeAuthorityFacts,
        RuntimeAuthorityRequest,
    )

    if type(request) is not RuntimeAuthorityRequest:
        raise ValueError("Runtime authority requires exact selectors.")
    request.__post_init__()
    if len(observations) != len(request.runtime_cursors) or any(
        type(value) is not CurrentStorageObservation or value.history != request.history
        for value in observations
    ):
        raise TransactionScopeError("Runtime authority has incomplete admission evidence.")
    dialect = components.dialect
    if any(value != observations[0] for value in observations):
        raise TransactionScopeError("Runtime authority observations describe different heads.")
    grouped = {}
    for row in records:
        grouped.setdefault(row["record_role"], []).append(row)
    grants = decode_scoped_grants(request.scoped_grants, grouped, components)
    settings = tuple(
        (
            plugin_id,
            _authority_settings_decode(
                grouped.pop(f"authority_settings_{index}_row", []),
                plugin_id,
                index,
                dialect=dialect,
            ),
        )
        for index, plugin_id in enumerate(request.settings_plugin_ids)
    )
    identity = None
    if request.include_identity:
        rows = [
            row
            for role in tuple(grouped)
            if role.startswith("identity_")
            for row in grouped.pop(role)
        ]
        identity = components.identity_decode(tuple(rows))
    ordinary = None
    if request.permission_request is not None:
        ordinary = permissions.decode_records(
            grouped.pop("permission_facts", []),
            permission_store,
            request.permission_request.caller_plugin_id,
            request.permission_request.capability_name,
            dialect=dialect,
        )
    if grouped:
        raise ValueError("Runtime authority returned unexpected facts.")
    return RuntimeAuthorityFacts(
        request,
        tuple(
            ProfilePreparationChanges(value.cursor, frozenset(), False, None)
            for value in observations
        ),
        settings,
        tuple(grants),
        ordinary,
        identity,
    )


def require_runtime_frontiers(additional, evidence, observation):
    from branespace.data_layer.common.transactions.canonical_commands.event_commands import (
        read_stored_event,
    )
    from branespace.data_layer.common.transactions.query_parts import (
        unchanged_preparation_frontiers,
    )
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    if not unchanged_preparation_frontiers(
        additional, evidence, observation, namespace="authority_cursor"
    ):
        raise CoreStorageUnavailable("Current storage admission is unavailable or changed.")
    for row in evidence:
        prefix = row["record_role"].removesuffix("row")
        if row[prefix + "sequence"] is not None:
            read_stored_event(
                {
                    name: row[prefix + name]
                    for name in (
                        "sequence",
                        "id",
                        "event_type",
                        "source",
                        "actor_id",
                        "payload_json",
                        "created_at",
                    )
                }
            )


def runtime_authority_inputs(session, request, components, parts, *, independent_owners=False):
    """One admission and one complete cursor/suffix proof per distinct older pin."""
    from branespace.data_layer.common.transactions.query_parts import preparation_frontier_part
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    from . import MAX_FACT_ROWS

    dialect = components.dialect
    cursors = tuple(dict.fromkeys(request.runtime_cursors))
    payloads = list(parts)

    def read(sql, values):
        return components.read(session._connection, sql, values)

    from branespace.data_layer.common.transactions.phase import (
        StorageObservationPhase,
        observed_preparation_cursor,
    )

    observation = (
        observed_preparation_cursor(session.preparation_changes)
        if type(session.transactions._storage_phase) is StorageObservationPhase
        else None
    )
    if observation is not None and (
        observation.history != request.history or observation.revision != session._expected_revision
    ):
        raise CoreStorageUnavailable("Runtime authority changed its pinned storage history.")
    records = []
    # The publication entry decoded its pinned event and checked the full
    # runtime suffix in this snapshot. Keep the other (possibly older) pins.
    phase = session.transactions._storage_phase
    if (
        observation is not None
        and type(phase) is StorageObservationPhase
        and phase._entry_visit is observation
    ):
        entry = getattr(phase, "_runtime_cursor", None)
        if observation.visit_runtime is not None or observation.visit_profile is not None:
            cursors = tuple(
                cursor
                for cursor in cursors
                if cursor not in (observation.visit_runtime, observation.visit_profile)
            )
        if (
            entry is not None
            and phase.scope is None
            and entry[0] is session.preparation_changes
            and entry[1] is observation
        ):
            cursors = tuple(cursor for cursor in cursors if cursor != entry[2])
    first = 0 if observation is not None else 1
    for offset in range(first, max(first + 1, len(cursors)), 8):
        additional = tuple((cursor, True) for cursor in cursors[offset : offset + 8])
        frontiers = tuple(
            preparation_frontier_part(
                cursor,
                i,
                runtime_only=True,
                dialect=dialect,
                namespace="authority_cursor",
                full_event=True,
            )
            for i, (cursor, _) in enumerate(additional)
        )
        count = min(16 - len(frontiers), len(payloads))
        batch = (*frontiers, *payloads[:count])
        del payloads[:count]
        if not batch and observation is not None:
            continue
        if observation is None:
            rows = admitted_records(
                components,
                read=read,
                history=request.history,
                cursor=cursors[0],
                parts=batch,
                maximum_rows=MAX_FACT_ROWS,
                independent_owners=independent_owners,
            )
            observation = components.storage_decode(
                rows,
                expected_identity=request.history.identity,
                expected_revision=session._expected_revision,
                expected_history=request.history,
                cursor=cursors[0],
            )
            require_physical_schema(session._connection, observation)
        else:
            sql, values = statement(
                batch,
                dialect=dialect,
                maximum_rows=MAX_FACT_ROWS,
                independent_owners=independent_owners,
            )
            rows = read(sql, values)
        evidence = []
        for row in rows:
            role = row["record_role"]
            if role.startswith("authority_cursor_"):
                evidence.append(row)
            elif not role.startswith("storage_"):
                records.append(row)
        if additional:
            require_runtime_frontiers(additional, evidence, observation)
    for offset in range(0, len(payloads), 16):
        sql, values = statement(
            payloads[offset : offset + 16],
            dialect=dialect,
            maximum_rows=MAX_FACT_ROWS,
            independent_owners=independent_owners,
        )
        records.extend(read(sql, values))
    return records, (observation,) * len(request.runtime_cursors)


def _runtime_authority_records(session, request, *, dialect, scope=None):
    """Fixed SQL and pure decoders; its concrete caller owns visibility and release."""
    from branespace.data_layer.common.transactions.observations import detached
    from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest

    from . import fixed_fact_program, installed_fact_components

    if type(request) is not RuntimeAuthorityRequest:
        raise ValueError("Runtime authority requires exact selectors.")
    request = detached(request)
    request.__post_init__()
    session._require_read_participants()
    if session.transactions._scope is not scope:
        raise TransactionScopeError("Detached runtime authority requires its exact owner.")
    if scope is not None:
        session.require_participants(scope)
    components = getattr(session, "_fact_components", None) or installed_fact_components(dialect)
    if components.dialect != dialect:
        raise TransactionScopeError("Runtime authority belongs to another adapter.")
    from dataclasses import replace

    from branespace.data_layer.common.transactions.admission_rows import read_observed_set
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase
    from branespace.kernel.ports.governance.authority_storage import RuntimeScopedGrantFacts

    def acquire(selected):
        parts = runtime_authority_payload_parts(selected, components=components)
        records, observations = runtime_authority_inputs(session, selected, components, parts)
        return decode_runtime_authority_records(
            selected,
            records,
            observations,
            components=components,
            permission_store=session.permissions,
        )

    phase = getattr(session.transactions, "_storage_phase", None)
    if (
        scope is None
        and type(phase) is StorageObservationPhase
        and phase.scope is None
        and phase.session is session
        and request.scoped_grants
        and type(session.scoped_permissions) is components.pair_readers[1]
        and fixed_fact_program(components)
    ):
        # Admission, Context and model owners may ask for overlapping sets on
        # this one snapshot. Each still checks its own policy after acquisition.
        result = None

        def acquire_missing(selectors):
            nonlocal result
            result = acquire(replace(request, scoped_grants=selectors))
            return tuple((fact.record, fact.event_revision) for fact in result.scoped_grants)

        pairs = read_observed_set(
            session.scoped_permissions,
            participant="scoped_permissions",
            keys=request.scoped_grants,
            read=acquire_missing,
        )
        if result is None:
            result = acquire(replace(request, scoped_grants=()))
        result = replace(
            result,
            request=request,
            scoped_grants=tuple(
                RuntimeScopedGrantFacts(selector, record, revision)
                for selector, (record, revision) in zip(request.scoped_grants, pairs, strict=True)
            ),
        )
    else:
        result = acquire(request)
    session._require_read_participants()
    return result


def acquire_permission_admission(provider, request, *, dialect):
    """One exact permission acquisition; no callback, lease, or verdict escapes.

    The single cursor and single ordinary-grant owner produce one statement on
    SQLite/PostgreSQL. Native adapters retain their existing fixed snapshots and
    admission shapes. The broader authority acquisition keeps its original
    snapshot requirement; this statement profile cannot admit its other shapes.
    """
    from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest

    if (
        type(request) is not RuntimeAuthorityRequest
        or request.permission_request is None
        or request.scoped_grants
    ):
        raise ValueError("Permission admission requires exact bounded selectors.")
    return _closed_grant_admission(provider, request, dialect=dialect)


def acquire_scoped_admission(provider, request, *, dialect):
    """Read one bounded set of canonical grants and its publication on the same snapshot."""
    from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest

    if type(request) is not RuntimeAuthorityRequest or not 1 <= len(request.scoped_grants) <= 4:
        raise ValueError("Scoped admission requires exact bounded selectors.")
    return _closed_grant_admission(provider, request, dialect=dialect)


def closed_components(provider, dialect):
    from . import installed_fact_components

    owner_name = {"mysql": "resources", "sqlserver": "connections"}.get(dialect, "connection_owner")
    selected = getattr(provider, owner_name)
    if selected is None:
        return installed_fact_components(dialect)
    return selected.fact_retention.components(dialect, lambda: installed_fact_components(dialect))


def host_runtime_changes(provider, history, cursor, *, dialect):
    """Read one runtime suffix and its database clock at the same visibility cut."""
    return host_preparation_frontiers(provider, history, ((cursor, True),), dialect=dialect)


def host_preparation_frontiers(provider, history, frontiers, *, dialect):
    """Read the actual runtime suffix and its database clock together for local preparation."""
    from branespace.data_layer.common.transactions.admission import read_history_pin
    from branespace.data_layer.common.transactions.observations import prompt_database_observation
    from branespace.data_layer.common.transactions.query_parts import (
        preparation_frontier_part,
        unchanged_preparation_frontiers,
    )
    from branespace.kernel.domain.extensions.preparation_changes import (
        ProfilePreparationChangeCursor,
        ProfilePreparationChanges,
    )

    from . import MAX_FACT_ROWS, closed_payload_rows, fixed_fact_program

    history = read_history_pin(provider.expected_history, history)
    components = closed_components(provider, dialect)
    if (
        type(frontiers) is not tuple
        or not 1 <= len(frontiers) <= 8
        or any(
            type(item) is not tuple
            or len(item) != 2
            or type(item[0]) is not ProfilePreparationChangeCursor
            or type(item[1]) is not bool
            for item in frontiers
        )
        or not fixed_fact_program(components)
    ):
        return NotImplemented
    with closed_fact_session(provider, history, components) as session:
        reader = session.preparation_changes
        if (
            type(reader) is not components.pair_readers[0]
            or reader._connection is not session._connection
            or reader._transactions is not session.transactions
            or getattr(reader.read, "__func__", None) is not components.preparation_read
        ):
            return NotImplemented
        lease = getattr(session._connection, "_lease", None)
        changes = (
            getattr(session.transactions, "_local_changes", None)
            if lease is None
            else lease._owner.changes
        )
        generation = None if changes is None else changes.prompt_generation
        parts = tuple(
            preparation_frontier_part(
                cursor, index, runtime_only=runtime_only, dialect=dialect, namespace="host_runtime"
            )
            for index, (cursor, runtime_only) in enumerate(frontiers)
        )
        acquired = closed_payload_rows(
            session, components, history, parts, previous_clock=None, maximum_rows=MAX_FACT_ROWS
        )
        if acquired is NotImplemented:
            return NotImplemented
        observation, clock, rows = acquired
        if not unchanged_preparation_frontiers(
            frontiers, tuple(rows), observation, namespace="host_runtime"
        ):
            return NotImplemented
        proof = None
        if clock is not None and generation is not None and changes.prompt_generation == generation:
            proof = prompt_database_observation(
                observation.history, observation.revision, clock, changes, generation
            )
        result = ProfilePreparationChanges(observation.cursor, frozenset(), False, None)
    return result, proof


def _closed_grant_admission(provider, request, *, dialect, context=None, graph_adapter=None):
    from branespace.data_layer.common.transactions.admission import read_history_pin
    from branespace.data_layer.common.transactions.observations import detached

    from . import fixed_fact_program

    if len(request.runtime_cursors) != 1 or request.settings_plugin_ids or request.include_identity:
        raise ValueError("Permission admission requires exact bounded selectors.")
    request = detached(request)
    request.__post_init__()
    history = read_history_pin(provider.expected_history, request.history)
    components = closed_components(provider, dialect)
    if request.scoped_grants and not fixed_fact_program(components):
        return NotImplemented
    with closed_fact_session(provider, history, components) as session:
        if (
            request.scoped_grants
            and type(session.scoped_permissions) is not components.pair_readers[1]
        ):
            return NotImplemented
        if context is None:
            return _runtime_authority_records(session, request, dialect=dialect)
        from branespace.data_layer.common.agent_custody.context_currentness.disclosure import (
            read_disclosure,
        )

        return read_disclosure(session, request, context, components, graph_adapter)
