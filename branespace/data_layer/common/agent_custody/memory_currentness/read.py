"""Closed fresh Memory inputs; changed frontiers use the unchanged full owner."""

from dataclasses import replace
from threading import get_ident

from branespace.data_layer.common.transactions.admission import (
    read_history_pin,
    require_physical_schema,
)
from branespace.data_layer.common.transactions.fact_readers import (
    MAX_FACT_ROWS,
    FactComponents,
    _runtime_authority_records,
    closed_components,
    closed_fact_session,
    closed_read_boundary,
    closed_read_phase,
    decode_runtime_authority_records,
    fixed_fact_program,
    installed_fact_components,
    runtime_authority_payload_parts,
)
from branespace.data_layer.common.transactions.observations import (
    detached,
    fixed_writer_reads_excluded,
)
from branespace.data_layer.common.transactions.phase import (
    DeferredStorageSession,
    StorageObservationPhase,
    observed_preparation_cursor,
    require_observation,
)
from branespace.data_layer.common.transactions.query_parts import (
    admitted_records,
    preparation_frontier_part,
    statement,
    unchanged_preparation_frontiers,
)
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChanges
from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest
from branespace.kernel.ports.memory.currentness import (
    MemoryParticipantFacts,
    MemoryParticipantFactsRequest,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

from .parts import (
    activation_part,
    decode_activation,
    frontiers,
)


def _require_pair_request(request):
    if (
        type(request) is not RuntimeAuthorityRequest
        or len(request.runtime_cursors) != 1
        or len(request.settings_plugin_ids) > 64
        or request.permission_request is not None
        or request.include_identity
        or not request.scoped_grants
        or any(
            grant.capability_name
            not in {"memory.recall", "memory.observe", "model.infer", "model.embed"}
            for grant in request.scoped_grants
        )
    ):
        raise ValueError("Memory pair authority requires exact bounded selectors.")
    request = detached(request)
    request.__post_init__()
    return request


def _pair_parts(session, request, components):
    from branespace.data_layer.common.transactions.canonical_commands import (
        command_implementations_current,
    )

    stores = (session.preparation_changes, session.scoped_permissions, session.settings)
    if (
        not fixed_fact_program(components)
        or tuple(map(type, stores)) != components.pair_readers
        or any(store._connection is not session._connection for store in stores)
        or not command_implementations_current((), participants=stores)
    ):
        return NotImplemented
    parts = runtime_authority_payload_parts(request, components=components)
    if len(parts) > 15:
        return NotImplemented
    frontier = preparation_frontier_part(
        request.runtime_cursors[0],
        0,
        runtime_only=True,
        dialect=components.dialect,
        namespace="memory_pair_frontier",
        full_event=True,
    )
    return (frontier, *parts)


def invocation_pair_parts(session, request, *, dialect):
    """Read the pair's direct grants with the invocation parents in this same native snapshot."""
    phase = session.transactions._storage_phase
    if (
        request is None
        or type(phase) is not StorageObservationPhase
        or phase.session is not session
        or phase.scope is not None
        and not fixed_writer_reads_excluded(session)
        or observed_preparation_cursor(session.preparation_changes) is None
    ):
        return (), None
    components = getattr(session, "_fact_components", None)
    if components is None:
        components = installed_fact_components(dialect)
    if type(components) is not FactComponents or components.dialect != dialect:
        return (), None
    parts = _pair_parts(session, _require_pair_request(request), components)
    return ((), None) if parts is NotImplemented else (parts, components)


def separate_invocation_pair(session, request, records, checkpoint, *, components):
    graph, memory = [], []
    for row in records:
        (
            memory
            if row["record_role"].startswith(("authority_", "memory_pair_frontier_"))
            else graph
        ).append(row)
    if len(memory) > MAX_FACT_ROWS:
        raise TransactionScopeError("Memory pair exceeds its bounded observation.")
    phase = session.transactions._storage_phase
    observation = observed_preparation_cursor(session.preparation_changes)
    result = _decode_pair(request, memory, observation, components)
    phase.require_read_unchanged(phase.scope, checkpoint)
    if result is not NotImplemented:
        phase._invocation_memory_pair = request, checkpoint, result
    return graph


def read_memory_pair_authority(session, request, *, dialect, scope=None):
    """Acquire the pair's exact fresh grants, settings and oldest cursor together."""
    request = _require_pair_request(request)
    transactions, phase = session.transactions, session.transactions._storage_phase
    if type(phase) is not StorageObservationPhase:
        return NotImplemented
    if (
        phase.session is not session
        or phase.scope is not scope
        or transactions._scope is not scope
        or phase.observation.history != request.history
    ):
        raise TransactionScopeError("Memory pair facts belong to another storage observation.")
    components = getattr(session, "_fact_components", None) or installed_fact_components(dialect)
    parts = _pair_parts(session, request, components)
    if parts is NotImplemented or components.dialect != dialect:
        return NotImplemented
    session.require_coherent_read()
    checkpoint = phase.checkpoint(scope)
    observation = observed_preparation_cursor(session.preparation_changes)
    if observation is None:
        return NotImplemented
    previous = getattr(phase, "_invocation_memory_pair", None)
    phase._invocation_memory_pair = None
    if (
        previous is not None
        and (scope is None or fixed_writer_reads_excluded(session))
        and previous[:2] == (request, phase.read_checkpoint(scope))
    ):
        result = previous[2]
    elif (
        phase.scope is None
        and phase._entry_visit is observation
        and request.runtime_cursors[0] in (observation.visit_runtime, observation.visit_profile)
    ):
        result = _runtime_authority_records(session, request, dialect=dialect)
    else:
        sql, values = statement(parts, dialect=dialect, maximum_rows=MAX_FACT_ROWS)
        result = _decode_pair(
            request, components.read(session._connection, sql, values), observation, components
        )
    session._require_read_participants()
    phase.require_unchanged(scope, checkpoint)
    return result if result is NotImplemented else detached(result)


def _decode_pair(request, rows, observation, components):
    from branespace.data_layer.common.transactions.canonical_commands.event_commands import (
        read_stored_event,
    )

    (cursor,) = request.runtime_cursors
    frontier_rows = tuple(
        row for row in rows if row["record_role"].startswith("memory_pair_frontier_")
    )
    if not unchanged_preparation_frontiers(
        ((cursor, True),), frontier_rows, observation, namespace="memory_pair_frontier"
    ):
        return NotImplemented
    (evidence,) = frontier_rows
    prefix = "memory_pair_frontier_0_"
    if evidence[prefix + "sequence"] is not None:
        read_stored_event(
            {
                name: evidence[prefix + name]
                for name in (
                    "sequence",
                    "id",
                    "event_type",
                    "actor_id",
                    "source",
                    "payload_json",
                    "created_at",
                )
            }
        )
    records = tuple(
        row
        for row in rows
        if not row["record_role"].startswith(("memory_pair_frontier_", "storage_"))
    )
    return decode_runtime_authority_records(request, records, (observation,), components=components)


def acquire_memory_pair_authority(provider, request, *, dialect):
    request = _require_pair_request(request)
    history = read_history_pin(provider.expected_history, request.history)
    components = closed_components(provider, dialect)
    if fixed_fact_program(components):
        with closed_fact_session(provider, history, components) as session:
            parts = _pair_parts(session, request, components)
            if parts is not NotImplemented:
                rows = admitted_records(
                    components,
                    history=history,
                    parts=parts,
                    maximum_rows=MAX_FACT_ROWS,
                    read=lambda sql, values: components.read(session._connection, sql, values),
                )
                observation = components.storage_decode(
                    rows,
                    expected_identity=history.identity,
                    expected_revision=session._expected_revision,
                    expected_history=history,
                    cursor=None,
                )
                require_observation(
                    observation,
                    identity=history.identity,
                    revision=session._expected_revision,
                    history=history,
                )
                require_physical_schema(session._connection, observation)
                result = _decode_pair(request, rows, observation, components)
                if result is not NotImplemented:
                    return detached(result)
    with (
        provider.phase_session(readonly=True, expected_history=history) as owner,
        owner.admitted_read() as (session, _),
    ):
        # The pair owns selected dependencies, not the whole plugin namespace.
        # Carry actual changed keys so an unrelated plugin does not revoke it.
        result = read_memory_pair_authority(session, request, dialect=dialect)
        if result is NotImplemented:
            changes = session.preparation_changes.read(
                cursor=request.runtime_cursors[0], runtime_only=True
            )
            at_head = replace(request, runtime_cursors=(changes.cursor,))
            result = _runtime_authority_records(session, at_head, dialect=dialect)
            result = replace(result, request=request, runtime_changes=(changes,))
    cleanup = getattr(session, "_fact_cleanup_receipt", None)
    if cleanup is None or cleanup.confirmed is not True:
        raise TransactionScopeError("Memory pair authority cleanup is unconfirmed.")
    return detached(result)


def acquire_memory_participant_facts(provider, request, *, dialect):
    if type(request) is not MemoryParticipantFactsRequest:
        raise ValueError("Memory facts require exact participant selectors.")
    request = detached(request)
    request.__post_init__()
    history = read_history_pin(provider.expected_history, request.history)
    attribute = {"mysql": "resources", "sqlserver": "connections"}.get(dialect, "connection_owner")
    selected = getattr(provider, attribute)
    components = (
        installed_fact_components(dialect)
        if selected is None
        else selected.fact_retention.components(dialect, lambda: installed_fact_components(dialect))
    )
    with closed_read_phase(provider, expected_history=history) as owner:
        if (
            type(owner) is not DeferredStorageSession
            or owner._closed
            or owner._entered
            or owner._used
            or owner._refresh_only
            or owner._source_only
            or owner._resource_only
            or owner._thread != get_ident()
        ):
            raise TransactionScopeError("Memory facts require a fresh native owner.")
        session, proof = owner._session, owner._session._idle_proof
        if (
            session.transactions._storage_phase is not None
            or session._expected_history != history
            or session._expected_revision != provider.expected_revision
        ):
            raise TransactionScopeError("Memory facts changed their selected native owner.")
        owner._entered = owner._used = True
        try:
            session._require_read_participants()
            if proof is not None:
                proof.begin_snapshot()
            with closed_read_boundary(session, dialect):
                result = _acquire(session, request, components)
            session._require_read_participants()
            if owner._closed:
                raise TransactionScopeError("Memory facts lost their native owner.")
            if proof is not None:
                proof.settle_snapshot()
        except BaseException:
            if proof is not None:
                proof.fail()
            raise
        finally:
            owner._entered = False
    cleanup = getattr(session, "_fact_cleanup_receipt", None)
    if cleanup is not None and cleanup.confirmed is not True:
        raise TransactionScopeError("Memory facts cleanup is unconfirmed.")
    return detached(result)


def read_memory_participant_facts(session, request, *, dialect, scope=None):
    """Join the caller's original admitted read or serialized writer.

    This method neither lends the session to a callback nor settles its lease.
    The enclosing owner retains its original callback and confirmation guards.
    """
    if type(request) is not MemoryParticipantFactsRequest:
        raise ValueError("Memory facts require exact participant selectors.")
    request = detached(request)
    request.__post_init__()
    transactions, phase = session.transactions, session.transactions._storage_phase
    if session._expected_history != request.history or transactions._scope is not scope:
        raise TransactionScopeError("Memory facts require their original admitted owner.")
    components = getattr(session, "_fact_components", None) or installed_fact_components(dialect)
    if type(components) is not FactComponents or components.dialect != dialect:
        raise TransactionScopeError("Memory facts belong to another native adapter.")
    fixed = (
        scope is None
        and fixed_fact_program(components)
        and all(globals().get(name) is value for name, value in _READ_PROGRAM)
    )
    if scope is None:
        if (
            type(phase) is not StorageObservationPhase
            or phase.session is not session
            or phase.scope is not None
        ):
            raise TransactionScopeError("Memory facts require an admitted read phase.")
        original = phase._initial
        if fixed:
            phase.require_read_unchanged(None, original)
        else:
            phase.require_unchanged(None, original)
        session.require_coherent_read()
        observation = phase.observation
        require_observation(
            observation,
            identity=request.history.identity,
            revision=session._expected_revision,
            history=request.history,
        )
    else:
        session.require_participants(scope)
        original = transactions.phase_checkpoint(scope)
        observation = None
    result = _acquire(session, request, components, expected_observation=observation)
    if result.needs_full_read:
        if fixed:
            phase.require_unchanged(None, original)
            fixed = False  # The public change-reader fallback retains native callback brackets.
        # Changed namespaces need actual keys, not another session. All reads
        # retain this owner's original snapshot and its mutation witness.
        changes = tuple(
            session.preparation_changes.read(cursor=cursor, runtime_only=True, scope=scope)
            for cursor in request.authority.runtime_cursors
        )
        metadata = (
            None
            if request.embedding_metadata_cursor is None
            else session.preparation_changes.read(
                cursor=request.embedding_metadata_cursor, scope=scope
            )
        )
        at_head = replace(
            request,
            authority=replace(
                request.authority, runtime_cursors=tuple(change.cursor for change in changes)
            ),
            embedding_metadata_cursor=None if metadata is None else metadata.cursor,
        )
        result = _acquire(session, at_head, components, expected_observation=observation)
        if result.needs_full_read:
            raise TransactionScopeError("Memory facts moved within their original snapshot.")
        result = replace(
            result,
            request=request,
            metadata_changes=metadata,
            authority=replace(result.authority, request=request.authority, runtime_changes=changes),
        )
    if session.transactions is not transactions or transactions._storage_phase is not phase:
        raise TransactionScopeError("Memory facts lost their original owner.")
    if scope is None:
        session.require_coherent_read()
        if (
            fixed
            and fixed_fact_program(components)
            and all(globals().get(name) is value for name, value in _READ_PROGRAM)
        ):
            phase.require_read_unchanged(None, original)
        else:
            phase.require_unchanged(None, original)
    else:
        transactions.require_phase_unchanged(scope, original)
    return detached(result)


def _acquire(session, request, components, *, expected_observation=None):
    dialect, history = components.dialect, request.history
    parts = tuple(
        preparation_frontier_part(
            cursor, index, runtime_only=runtime_only, dialect=dialect, namespace="memory_frontier"
        )
        for index, (cursor, runtime_only) in enumerate(frontiers(request))
    )
    module = columns = None
    if request.authority.settings_plugin_ids:
        part, module, columns = activation_part(request, dialect=dialect)
        parts += (part,)
    parts += runtime_authority_payload_parts(request.authority, components=components)
    rows = admitted_records(
        components,
        history=history,
        parts=parts,
        maximum_rows=MAX_FACT_ROWS,
        read=lambda sql, values: components.read(session._connection, sql, values),
    )
    admission = tuple(row for row in rows if row["record_role"].startswith("storage_"))
    records = tuple(row for row in rows if not row["record_role"].startswith("storage_"))
    observation = components.storage_decode(
        admission,
        expected_identity=history.identity,
        expected_revision=session._expected_revision,
        expected_history=history,
        cursor=None,
    )
    require_physical_schema(session._connection, observation)
    require_observation(
        observation, identity=history.identity, revision=session._expected_revision, history=history
    )
    if expected_observation is not None and (
        observation.history != expected_observation.history
        or observation.revision != expected_observation.revision
        or observation.cursor != expected_observation.cursor
    ):
        raise TransactionScopeError("Memory facts changed their original read observation.")
    expected_roles = {f"memory_frontier_{index}_row" for index in range(len(frontiers(request)))}
    if module is not None:
        expected_roles.add("memory_activation")
    if any(
        row["record_role"].startswith("memory_") and row["record_role"] not in expected_roles
        for row in records
    ):
        raise ValueError("Memory facts returned an unrequested owner.")
    frontier_rows = tuple(
        row for row in records if row["record_role"].startswith("memory_frontier_")
    )
    if not unchanged_preparation_frontiers(
        frontiers(request),
        frontier_rows,
        observation,
        namespace="memory_frontier",
    ):
        # This is an optimization miss, never an observed absence or permission
        # result. No frontier or payload from this query can escape in the miss.
        return MemoryParticipantFacts(request, None, (), None, True)
    activation_rows = tuple(row for row in records if row["record_role"] == "memory_activation")
    if module is None and activation_rows:
        raise ValueError("Memory facts returned an unrequested activation.")
    activations = (
        ()
        if module is None
        else decode_activation(
            activation_rows,
            request=request,
            module=module,
            columns=columns,
        )
    )
    authority = decode_runtime_authority_records(
        request.authority,
        tuple(row for row in records if not row["record_role"].startswith("memory_")),
        (observation,) * len(request.authority.runtime_cursors),
        components=components,
    )
    metadata = (
        None
        if request.embedding_metadata_cursor is None
        else (ProfilePreparationChanges(observation.cursor, frozenset(), False, None))
    )
    return MemoryParticipantFacts(request, authority, activations, metadata, False)


_READ_PROGRAM = tuple((name, value) for name, value in tuple(globals().items()) if callable(value))
