"""Bounded conversation and personal-turn evidence for one Context acquisition."""

from branespace.data_layer.common.agent_custody.currentness.invocation_private import (
    private_inventory_part,
    private_ownership_parts,
)
from branespace.data_layer.common.agent_custody.turns.graph import _Native
from branespace.data_layer.common.agent_custody.turns.records import (
    SELECTION_FIELDS,
    TURN_FIELDS,
)
from branespace.kernel.domain.agents.sessions.deletion import RESTORED_DELETION_EVENT
from branespace.kernel.domain.agents.sessions.personal_turns import TURN_EVENT_TYPES
from branespace.kernel.domain.agents.sessions.session_turns import (
    CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
)
from branespace.kernel.ports.models.currentness import ConversationContextSelector

EVENT_FIELDS = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")
BRANE_FIELDS = ("id", "brane_type", "source_event_id", "created_at")
MODEL_PRESET_FIELDS = (
    "preset_id",
    "display_name",
    "agent_provider_id",
    "agent_provider_plugin_id",
    "model_provider_id",
    "model_provider_plugin_id",
    "model_id",
    "compaction_provider_id",
    "compaction_provider_plugin_id",
    "revision",
    "status",
    "created_at",
    "updated_at",
    "deleted_at",
)
# Ownership1/graph4, conversation1, projection1, lifecycle9 (overflow), witness1.
MAXIMUM_ROWS = 17


def model_preset_part(preset_id, *, dialect):
    native = _Native(dialect)
    return (
        [
            "ctx_model_preset AS (SELECT * FROM "
            + native.table("agent_run_model_only_composition_presets")
            + " WHERE preset_id="
            + native.bind("ctx_preset_id")
            + ")"
        ],
        [
            "SELECT 'ctx_model_preset' AS record_role,preset_id AS record_key,0 AS record_position "
            "FROM ctx_model_preset"
        ],
        ["mp." + key + " AS ctx_mp_" + key for key in MODEL_PRESET_FIELDS],
        [
            "LEFT JOIN ctx_model_preset mp ON k.record_role='ctx_model_preset' AND k.record_key=mp.preset_id"
        ],
        {"ctx_preset_id": preset_id},
    )


def _personal_parts(turn_id, *, native):
    bind, table, dialect = native.bind, native.table, native.dialect
    cohort = "history_transition_id" if dialect == "sqlite" else "history_id"
    parameters = {"ctx_turn_id": turn_id}
    parameters.update({f"ctx_kind_{index}": kind for index, kind in enumerate(TURN_EVENT_TYPES)})
    kinds = ",".join(bind(f"ctx_kind_{index}") for index in range(len(TURN_EVENT_TYPES)))
    ordinal = "CAST(ordinal AS SIGNED)" if dialect == "mysql" else "ordinal"
    return (
        [
            f"ctx_turn AS (SELECT * FROM {table('conversation_agent_turns')} "
            f"WHERE turn_id={bind('ctx_turn_id')})",
            "ctx_lifecycle AS (SELECT e.id,e.sequence,ROW_NUMBER() OVER "
            f"(ORDER BY e.sequence) AS ordinal FROM {table('events')} e "
            f"WHERE e.event_type IN ({kinds}) "
            f"AND ({native.match('turn_id', value=bind('ctx_turn_id'))}))",
        ],
        [
            "SELECT 'ctx_turn' AS record_role,turn_id AS record_key,0 AS record_position FROM ctx_turn",
            "SELECT 'ctx_lifecycle' AS record_role,id AS record_key,"
            f"{ordinal} AS record_position FROM ctx_lifecycle WHERE ordinal<=9",
        ],
        [f"ct.{name} AS ctx_turn_{name}" for name in (*TURN_FIELDS, *SELECTION_FIELDS, cohort)]
        + [f"ce.{name} AS ctx_event_{name}" for name in EVENT_FIELDS],
        [
            "LEFT JOIN ctx_turn ct ON k.record_role='ctx_turn' AND ct.turn_id=k.record_key",
            f"LEFT JOIN {table('events')} ce ON k.record_role='ctx_lifecycle' AND ce.id=k.record_key",
        ],
        parameters,
    )


def context_graph_parts(request, *, dialect, ownership_columns, function_turn):
    native = _Native(dialect)
    bind, table = native.bind, native.table
    conversation = (
        [
            f"ctx_conversation AS (SELECT * FROM {table('branes')} "
            f"WHERE id={bind('ctx_conversation_id')})"
        ],
        [
            "SELECT 'ctx_conversation' AS record_role,id AS record_key,0 AS record_position "
            "FROM ctx_conversation"
        ],
        [f"cb.{name} AS ctx_brane_{name}" for name in BRANE_FIELDS]
        + [f"cc.{name} AS ctx_creation_{name}" for name in EVENT_FIELDS],
        [
            "LEFT JOIN ctx_conversation cb ON k.record_role='ctx_conversation' AND cb.id=k.record_key",
            f"LEFT JOIN {table('events')} cc ON cc.id=cb.source_event_id",
        ],
        {"ctx_conversation_id": request.conversation_id},
    )
    parts = [
        *private_ownership_parts(
            request.conversation_id, dialect=dialect, ownership_columns=ownership_columns
        ),
        conversation,
    ]
    flags = [
        f"CASE WHEN EXISTS (SELECT 1 FROM {table('core_history_deletion_exclusions')}) "
        f"OR EXISTS (SELECT 1 FROM {table('events')} WHERE event_type={bind('ctx_exclusion_kind')}) "
        "THEN 1 ELSE 0 END AS ctx_exclusions",
    ]
    parameters = {"ctx_exclusion_kind": RESTORED_DELETION_EVENT}
    if type(request.owner) is ConversationContextSelector:
        if request.owner.claimed.command_origin == "remote.channel":
            if function_turn is not None:
                parts.append(
                    private_inventory_part(
                        function_turn.turn.conversation_id,
                        dialect=dialect,
                        after_sequence=function_turn.turn.accepted_event_sequence - 1,
                    )
                )
        else:
            parts.append(_personal_parts(request.owner.claimed.turn_id, native=native))
            flags += [
                f"CASE WHEN EXISTS (SELECT 1 FROM {table('conversation_agent_turn_attachments')} "
                f"WHERE turn_id={bind('ctx_attachment_turn')}) OR EXISTS (SELECT 1 FROM "
                f"{table('relation_participants')} p JOIN {table('relations')} r ON r.id=p.relation_id "
                f"WHERE p.target_type='brane' AND p.target_id={bind('ctx_attachment_turn')} "
                f"AND r.relation_type={bind('ctx_attachment_kind')}) THEN 1 ELSE 0 END AS ctx_attachments",
                f"CASE WHEN EXISTS (SELECT 1 FROM {table('events')} h WHERE "
                "h.event_type='kernel.storage.history_transitioned.v1' "
                "AND h.sequence>(SELECT MIN(sequence) FROM ctx_lifecycle) "
                "AND h.sequence<=(SELECT MAX(sequence) FROM ctx_lifecycle)) "
                "THEN 1 ELSE 0 END AS ctx_transition",
            ]
            parameters.update(
                {
                    "ctx_attachment_turn": request.owner.claimed.turn_id,
                    "ctx_attachment_kind": CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
                }
            )
    flag_names = tuple(field.rsplit(" AS ", 1)[1] for field in flags)
    parts.append(
        (
            [
                "ctx_witness_data AS (SELECT "
                + ",".join(flags)
                + (" FROM dual" if dialect == "oracle" else "")
                + ")"
            ],
            [
                "SELECT 'ctx_witness' AS record_role,'1' AS record_key,0 AS record_position"
                + (" FROM dual" if dialect == "oracle" else "")
            ],
            [f"cw.{name} AS {name}" for name in flag_names],
            ["LEFT JOIN ctx_witness_data cw ON k.record_role='ctx_witness'"],
            parameters,
        )
    )
    return tuple(parts), flag_names
