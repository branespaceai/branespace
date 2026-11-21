"""Acquire a private conversation's first read beside the selected store's admission."""

from dataclasses import dataclass
from sys import modules

from branespace.data_layer.agent_custody.inputs.snapshot import QueueSessionHeads
from branespace.data_layer.agent_custody.turns.private_owner import (
    _private_query,
    private_session_readers_current,
)
from branespace.data_layer.agent_custody.turns.records import SELECTION_FIELDS, TURN_FIELDS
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
    metadata = modules[type(store).__module__]
    config = getattr(metadata, "_PRIVATE_SESSION_READERS", None)
    if config is None or not private_session_readers_current(store, config):
        return None
    dialect = session._fact_components.dialect
    selector = getattr(metadata, {"sqlite": "_PRIVATE_SESSION_SELECT", "postgresql": "_PRIVATE_SELECT"}
                       .get(dialect, "SELECT_PRIVATE_SESSION"))
    principal = PrincipalScope(known.value.principal_id, known.value.private_space_id)
    heads = (None if request.queue is None else QueueSessionHeads(
        request.queue == "inventory", include_latest=True, include_route=request.queue == "submission",
        requested_input_id=request.input_id,
    ))
    ctes, selection, source, order, parameters, bound, head_fields = _private_query(
        store, request.conversation_id, principal, dialect, selector, heads, request.turn_id,
    )
    owner_columns = vars(modules[type(store._ownership).__module__])["_FACT_COLUMNS"]
    fields = (
        "has_transition", "orphan_exclusion", *AgentSessionRecord.__dataclass_fields__,
        "owner_relation_id", "owner_event_id", "candidate_count", "candidate_id",
        *("owned_" + name for name in ResourceOwnership.__dataclass_fields__),
        *(alias + "_" + name for alias, names in owner_columns.items() for name in names),
        *("q_" + name for name in head_fields),
    )
    if heads is not None and heads.requested_input_id is not None:
        fields += ("queue_input_present",)
    if heads is not None or request.turn_id is not None:
        cohort = "history_transition_id" if dialect == "sqlite" else "history_id"
        fields += ("inventory_turn_id", *("ctx_turn_" + name for name in (*TURN_FIELDS, *SELECTION_FIELDS, cohort)),
                   "lifecycle_rows", "attachment_rows", "ptr_exclusions", "ptr_transition", "ptr_attachment_graph")
    part = (
        (*ctes, "visit_private AS (SELECT ROW_NUMBER() OVER (ORDER BY " + order
         + ") AS visit_position," + selection + " " + source + ")"),
        ("SELECT 'visit_private' AS record_role,'1' AS record_key,visit_position AS record_position FROM visit_private",),
        tuple(f"vp.{key} AS vp_{key}" for key in fields),
        ("LEFT JOIN visit_private vp ON k.record_role='visit_private' AND vp.visit_position=k.record_position",),
        parameters,
    )
    from branespace.data_layer.agent_custody.currentness.profiles import model_preset_visit

    preset = model_preset_visit(session.presets, request.model_preset_id, dialect)
    return PrivateVisit(request, principal, fields, head_fields, bound, part, preset)


def private_rows(visit, records):
    selected = sorted((row for row in records if row["record_role"] == "visit_private"),
                      key=lambda row: row["record_position"])
    if not 1 <= len(selected) <= visit.bound or any(
        row["record_position"] != index for index, row in enumerate(selected, 1)
    ):
        raise TransactionScopeError("Private session rows exceed the admitted selector.")
    return (visit.request, visit.principal, visit.heads,
            tuple({key: row["vp_" + key] for key in visit.fields} for row in selected))


def admitted_private_rows(phase, conversation_id, principal, heads, turn_id):
    from branespace.data_layer.transactions.admission_rows import initial_writer_admission

    entry = phase.observation
    if phase._entry_visit is not entry or getattr(entry, "private_session", None) is None:
        return None
    request, owner, fields, rows = entry.private_session
    if request.conversation_id != conversation_id or request.turn_id != turn_id or owner != principal:
        return None
    if heads is None:
        if request.queue is not None:
            return None
    elif (type(heads) is not QueueSessionHeads or not heads.include_latest
          or heads.requested_input_id != request.input_id
          or (heads.inventory, heads.include_route) != (request.queue == "inventory", request.queue == "submission")):
        return None
    if phase.scope is not None and initial_writer_admission(phase) is not entry:
        return None
    return tuple(row.copy() for row in rows), fields
