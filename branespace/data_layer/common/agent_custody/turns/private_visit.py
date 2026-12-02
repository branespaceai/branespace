"""Acquire a private conversation's first read beside the selected store's admission."""

from dataclasses import dataclass
from sys import modules

from branespace.data_layer.common.agent_custody.availability.idle_proof import NoWorkLease
from branespace.data_layer.common.agent_custody.inputs.snapshot import QueueSessionHeads
from branespace.data_layer.common.agent_custody.turns.candidates import (
    worker_frontier_query,
    worker_page,
)
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.data_layer.common.agent_custody.turns.private_owner import (
    _private_query,
    ownership_fact_columns,
    private_metadata_namespace,
    private_session_readers_current,
)
from branespace.data_layer.common.agent_custody.turns.records import SELECTION_FIELDS, TURN_FIELDS
from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionRecord
from branespace.kernel.domain.governance.identity import (
    LocalIdentity,
    PrincipalScope,
    ResourceOwnership,
)
from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


@dataclass(frozen=True, slots=True)
class PrivateVisit:
    request: PersonalConversationRead
    principal: PrincipalScope
    fields: tuple
    heads: tuple
    bound: int
    part: tuple
    model_preset: tuple | None
    inputs: object | None
    route: tuple | None


def private_visit(session, request):
    """The last local principal selects rows; the caller must independently prove that principal."""
    if type(request) is not PersonalConversationRead:
        return None
    retention = getattr(session, "_fact_retention_scope", None)
    if retention is None or retention.namespace.history.transition_event_id is not None:
        return None
    known = retention.known("identity")
    if known is None or type(known.value) is not LocalIdentity:
        return None
    store = session.conversations
    metadata = private_metadata_namespace(store)
    config = metadata.get("_PRIVATE_SESSION_READERS")
    if config is None or not private_session_readers_current(store, config):
        return None
    dialect = session._fact_components.dialect
    if dialect == "oracle" and request.queue == "claim":
        # A claim can join its command, worker and plugin history into one
        # expensive Oracle plan. Its ordinary readers use bounded queries in
        # the same transaction and still validate ownership before dispatch.
        return None
    selector = metadata[
        {"sqlite": "_PRIVATE_SESSION_SELECT", "postgresql": "_PRIVATE_SELECT"}.get(
            dialect, "SELECT_PRIVATE_SESSION"
        )
    ]
    principal = PrincipalScope(known.value.principal_id, known.value.private_space_id)
    heads = (
        None
        if request.queue in (None, "preparation")
        else QueueSessionHeads(
            request.queue in ("inventory", "claim"),
            include_latest=True,
            include_route=request.queue == "submission",
            requested_input_id=request.input_id if request.queue == "inventory" else None,
        )
    )
    ctes, selection, source, order, parameters, bound, head_fields = _private_query(
        store,
        request.conversation_id,
        principal,
        dialect,
        selector,
        heads,
        request.turn_id,
    )
    owner_columns = ownership_fact_columns(store._ownership)
    fields = (
        "has_transition",
        "orphan_exclusion",
        *AgentSessionRecord.__dataclass_fields__,
        "owner_relation_id",
        "owner_event_id",
        "candidate_count",
        "candidate_id",
        *("owned_" + name for name in ResourceOwnership.__dataclass_fields__),
        *(alias + "_" + name for alias, names in owner_columns.items() for name in names),
        *("q_" + name for name in head_fields),
    )
    if heads is not None and heads.requested_input_id is not None:
        fields += ("queue_input_present",)
    if heads is not None or request.turn_id is not None:
        cohort = "history_transition_id" if dialect == "sqlite" else "history_id"
        fields += (
            "inventory_turn_id",
            *("ctx_turn_" + name for name in (*TURN_FIELDS, *SELECTION_FIELDS, cohort)),
            "lifecycle_rows",
            "attachment_rows",
            "ptr_exclusions",
            "ptr_transition",
            "ptr_attachment_graph",
        )
    part = (
        (
            *ctes,
            "visit_private AS (SELECT ROW_NUMBER() OVER (ORDER BY "
            + order
            + ") AS visit_position,"
            + selection
            + " "
            + source
            + ")",
        ),
        (
            "SELECT 'visit_private' AS record_role,'1' AS record_key,visit_position AS record_position "
            "FROM visit_private",
        ),
        tuple(f"vp.{key} AS vp_{key}" for key in fields),
        (
            "LEFT JOIN visit_private vp ON k.record_role='visit_private' AND vp.visit_position=k.record_position",
        ),
        parameters,
    )
    from branespace.data_layer.common.agent_custody.currentness.profiles import model_preset_visit

    preset = model_preset_visit(session.presets, request.model_preset_id, dialect)
    from branespace.data_layer.common.agent_custody.inputs.snapshot import input_visit

    route = None
    if request.routing_attempt_id is not None and (
        session.transactions._scope is None or fixed_writer_reads_excluded(session)
    ):
        from branespace.data_layer.common.agent_custody.inputs.routing_reads import (
            RoutingReadAdapter,
        )

        attempts = session.routing_attempts
        reader = getattr(modules.get(type(attempts).__module__), "_ROUTING_READS", None)
        if type(reader) is RoutingReadAdapter and reader.eligible(attempts):
            route_part, route_fields, _ = reader.context_part(request.routing_attempt_id)
            # Private ownership and routing use different event kinds.
            native = _Native(dialect)
            before, after = native.bind("kind"), native.bind("visit_route_kind")
            values = dict(route_part[4])
            values["visit_route_kind"] = values.pop("kind")
            route_part = (
                *[tuple(sql.replace(before, after) for sql in group) for group in route_part[:4]],
                values,
            )
            route = route_part, route_fields
    return PrivateVisit(
        request,
        principal,
        fields,
        head_fields,
        bound,
        part,
        preset,
        input_visit(session, request, principal),
        route,
    )


def private_rows(visit, records):
    selected = sorted(
        (row for row in records if row["record_role"] == "visit_private"),
        key=lambda row: row["record_position"],
    )
    if not 1 <= len(selected) <= visit.bound or any(
        row["record_position"] != index for index, row in enumerate(selected, 1)
    ):
        raise TransactionScopeError("Private session rows exceed the admitted selector.")
    return (
        visit.request,
        visit.principal,
        visit.heads,
        tuple({key: row["vp_" + key] for key in visit.fields} for row in selected),
    )


def admitted_private_rows(phase, conversation_id, principal, heads, turn_id):
    from branespace.data_layer.common.transactions.admission_rows import initial_writer_admission

    entry = phase.observation
    if phase._entry_visit is not entry or getattr(entry, "private_session", None) is None:
        return None
    request, owner, fields, rows = entry.private_session
    if (
        request.conversation_id != conversation_id
        or request.turn_id != turn_id
        or owner != principal
    ):
        return None
    if heads is None:
        if request.queue not in (None, "preparation"):
            return None
    elif (
        type(heads) is not QueueSessionHeads
        or not heads.include_latest
        or heads.requested_input_id != (request.input_id if request.queue == "inventory" else None)
        or (heads.inventory, heads.include_route)
        != (request.queue in ("inventory", "claim"), request.queue == "submission")
    ):
        return None
    if phase.scope is not None and initial_writer_admission(phase) is not entry:
        return None
    return tuple(row.copy() for row in rows), fields


def admitted_or_current_ownership(owner, resource_id, principal):
    """Reuse a complete positive ownership graph from this visit's private conversation read."""
    from branespace.data_layer.common.transactions.admission_rows import initial_writer_admission
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    phase = getattr(owner._transactions, "_storage_phase", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase.session.ownership is not owner
        or phase._entry_visit is not phase.observation
        or phase.observation.private_session is None
    ):
        return owner._get_owned(resource_id, principal)
    request, admitted, _, rows = phase.observation.private_session
    metadata = phase.session.conversations
    configuration = private_metadata_namespace(metadata).get("_PRIVATE_SESSION_READERS")
    if (
        request.conversation_id != resource_id
        or admitted != principal
        or request.queue != "preparation"
        or configuration is None
        or not private_session_readers_current(metadata, configuration)
        or metadata._ownership is not owner
        or not rows
        or rows[0]["conversation_id"] != resource_id
        or rows[0]["has_transition"] != 0
        or rows[0]["orphan_exclusion"] != 0
        or phase.scope is not None
        and initial_writer_admission(phase) is not phase.observation
    ):
        return owner._get_owned(resource_id, principal)
    phase.require_scope(phase.scope)
    checked = ResourceOwnership(
        **{name: rows[0]["owned_" + name] for name in ResourceOwnership.__dataclass_fields__}
    )
    if checked != metadata._ownership_record(rows[0], principal):
        return owner._get_owned(resource_id, principal)
    resource = owner._require_ownership_records(
        checked, rows if rows[0]["n_id"] is not None else ()
    )
    return checked, resource


_FRONTIER = ("sequence", "id", "turn_projection_revision", "has_active")


@dataclass(frozen=True, slots=True)
class WorkerVisit:
    prior: tuple | None
    fields: tuple
    parts: tuple


def worker_visit(session):
    proof = session.personal_turns._no_work_proof
    if type(proof) is not NoWorkLease:
        return None
    prior = proof.frontier()
    native = _Native(session._fact_components.dialect)
    frontier = (
        ("wc_frontier AS (" + worker_frontier_query(native) + ")",),
        (
            "SELECT 'visit_worker_frontier' AS record_role,'1' AS record_key,0 AS record_position FROM wc_frontier",
        ),
        tuple(f"wf.{key} AS wf_{key}" for key in _FRONTIER),
        ("LEFT JOIN wc_frontier wf ON k.record_role='visit_worker_frontier'",),
        {},
    )
    if prior is None:
        return WorkerVisit(None, (), (frontier,))
    ctes, records, values = worker_page(native, prior, None, 4)
    history = (
        "candidate_history_transition_id" if native.dialect == "sqlite" else "candidate_history_id"
    )
    fields = (
        "selected_turn_id",
        "candidate_projected",
        "candidate_state",
        history,
        "sequence",
        "id",
        "event_type",
        "actor_id",
        "source",
        "payload_json",
        "created_at",
    )
    page = (
        (
            *ctes,
            "wc_records AS (" + records + ")",
            "wc_page AS (SELECT w.*,ROW_NUMBER() OVER "
            "(ORDER BY w.selected_turn_id,w.sequence) AS wc_position FROM wc_records w)",
        ),
        (
            "SELECT 'visit_worker_page' AS record_role,'1' AS record_key,wc_position AS record_position FROM wc_page",
        ),
        tuple(f"wp.{key} AS wp_{key}" for key in fields),
        (
            "LEFT JOIN wc_page wp ON k.record_role='visit_worker_page' AND wp.wc_position=k.record_position",
        ),
        values,
    )
    return WorkerVisit(prior, fields, (frontier, page))


def worker_rows(visit, records):
    head = [row for row in records if row["record_role"] == "visit_worker_frontier"]
    if len(head) != 1 or head[0]["record_key"] != "1" or head[0]["record_position"] != 0:
        return (
            None  # The ordinary validator reports missing or contradictory evidence when requested.
        )
    frontier = tuple((key, head[0]["wf_" + key]) for key in _FRONTIER)
    if not visit.fields:
        return frontier, None, None
    rows = sorted(
        (row for row in records if row["record_role"] == "visit_worker_page"),
        key=lambda row: row["record_position"],
    )
    if len(rows) > 36 or any(
        row["record_position"] != i or row["record_key"] != "1" for i, row in enumerate(rows, 1)
    ):
        raise TransactionScopeError("The worker page exceeds its original acquisition.")
    return (
        frontier,
        visit.prior,
        tuple({key: row["wp_" + key] for key in visit.fields} for row in rows),
    )


def admitted_worker_rows(personal):
    from branespace.data_layer.common.transactions.admission_rows import initial_writer_admission
    from branespace.data_layer.common.transactions.phase import StorageObservationPhase

    phase = getattr(personal._transactions, "_storage_phase", None)
    if (
        type(phase) is not StorageObservationPhase
        or phase.session.personal_turns is not personal
        or phase._entry_visit is not phase.observation
        or phase.observation.worker_candidates is None
    ):
        return None
    phase.require_scope(phase.scope)
    if phase.scope is not None and initial_writer_admission(phase) is None:
        return None
    return phase.observation.worker_candidates
