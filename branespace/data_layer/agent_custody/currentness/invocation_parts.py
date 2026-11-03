"""One finite query for an invocation's already selected native fact graph."""

from branespace.data_layer.agent_custody.currentness.invocation_private import (
    private_invocation_parts,
)
from branespace.data_layer.agent_custody.currentness.parents import _parts
from branespace.data_layer.agent_custody.turns.graph import _Native, turn_graph_parts
from branespace.data_layer.agent_custody.turns.run_binding import run_turn_sources
from branespace.kernel.domain.agents.sessions.deletion import RESTORED_DELETION_EVENT
from branespace.kernel.domain.agents.sessions.session_turns import (
    CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
)
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
)

TURN_FIELDS = tuple(
    name
    for name in AgentSessionTurnRecord.__dataclass_fields__
    if name not in {"selection", "attachments", "attachment_egress_confirmed"}
)
SELECTION_FIELDS = tuple(AgentSessionTurnSelection.__dataclass_fields__)
# Parents3, Run sources8, projection1, lifecycle/graph49, identity16 (overflow),
# challenges6 (overflow), ownership1/graph4/candidate1, and the single witness.
MAXIMUM_ROWS = 90


def invocation_parts(request, *, dialect, identity_parts, challenge_fields, ownership_columns,
                     parents_request=None):
    native = _Native(dialect)
    bind, table = native.bind, native.table
    source_ctes, parameters = run_turn_sources(
        dialect=dialect,
        job_id=request.job_id,
        run_id=request.run_id,
    )
    source_ctes.append(
        "iv_run_sources AS ("
        + " UNION ALL ".join(
            f"SELECT {i} AS source_id,turn_id FROM run_turn_source{i}" for i in range(4)
        )
        + ")"
    )
    source_ctes.append(
        "iv_run_rows AS (SELECT turn_id,ROW_NUMBER() OVER "
        "(ORDER BY source_id,turn_id) AS ordinal FROM iv_run_sources)"
    )
    ordinal = "CAST(ordinal AS SIGNED)" if dialect == "mysql" else "ordinal"
    sources = (
        source_ctes,
        [
            f"SELECT 'iv_run' AS record_role,'1' AS record_key,{ordinal} AS record_position "
            "FROM iv_run_rows"
        ],
        ["iv_source.turn_id AS iv_run_turn_id"],
        [
            "LEFT JOIN iv_run_rows iv_source ON k.record_role='iv_run' "
            "AND iv_source.ordinal=k.record_position"
        ],
        parameters,
    )
    history_field = "history_transition_id" if dialect == "sqlite" else "history_id"
    projection = (
        [
            f"iv_projection AS (SELECT * FROM {table('conversation_agent_turns')} "
            f"WHERE turn_id={bind('iv_turn_id')})"
        ],
        [
            "SELECT 'iv_projection' AS record_role,turn_id AS record_key,0 AS record_position "
            "FROM iv_projection"
        ],
        [
            f"iv_turn.{name} AS iv_turn_{name}"
            for name in (*TURN_FIELDS, *SELECTION_FIELDS, history_field)
        ],
        [
            "LEFT JOIN iv_projection iv_turn ON k.record_role='iv_projection' "
            "AND iv_turn.turn_id=k.record_key"
        ],
        {"iv_turn_id": request.turn_id},
    )
    # The challenge selector comes from the bounded canonical lifecycle, never
    # from a caller or the mutable turn projection.
    challenges = (
        [
            f"iv_challenge_ids AS (SELECT {native.identity('initial_challenge_id')} AS challenge_id "
            f"FROM ft_turn_lifecycle l JOIN {table('events')} e ON e.id=l.id "
            f"WHERE l.ordinal<=6 AND e.event_type={bind('iv_bound_kind')})",
            f"iv_challenges AS (SELECT c.* FROM {table('agent_run_sequential_supervised_challenges')} c "
            "WHERE c.challenge_id IN (SELECT challenge_id FROM iv_challenge_ids))",
        ],
        [
            "SELECT 'iv_challenge' AS record_role,challenge_id AS record_key,0 AS record_position "
            "FROM iv_challenges"
        ],
        [f"iv_challenge.{name} AS iv_challenge_{name}" for name in challenge_fields],
        [
            "LEFT JOIN iv_challenges iv_challenge ON k.record_role='iv_challenge' "
            "AND iv_challenge.challenge_id=k.record_key"
        ],
        {"iv_bound_kind": FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE},
    )
    witness = (
        [],
        [
            "SELECT 'iv_witness' AS record_role,'1' AS record_key,0 AS record_position"
            + (" FROM dual" if dialect == "oracle" else "")
        ],
        [
            f"CASE WHEN EXISTS (SELECT 1 FROM {table('conversation_agent_turn_attachments')} "
            f"WHERE turn_id={bind('iv_attachment_turn')}) OR EXISTS (SELECT 1 FROM "
            f"{table('relation_participants')} p JOIN {table('relations')} r ON r.id=p.relation_id "
            f"WHERE p.target_type='brane' AND p.target_id={bind('iv_attachment_turn')} "
            f"AND r.relation_type={bind('iv_attachment_kind')}) THEN 1 ELSE 0 END AS iv_attachments",
            f"CASE WHEN EXISTS (SELECT 1 FROM {table('events')} h WHERE "
            "h.event_type='kernel.storage.history_transitioned.v1' "
            f"AND h.sequence>(SELECT MIN(e.sequence) FROM {table('events')} e "
            "JOIN ft_turn_lifecycle l ON l.id=e.id) "
            f"AND h.sequence<=(SELECT MAX(e.sequence) FROM {table('events')} e "
            "JOIN ft_turn_lifecycle l ON l.id=e.id)) THEN 1 ELSE 0 END AS iv_transition",
            f"CASE WHEN EXISTS (SELECT 1 FROM {table('core_history_deletion_exclusions')}) "
            f"OR EXISTS (SELECT 1 FROM {table('events')} WHERE event_type={bind('iv_exclusion_kind')}) "
            "THEN 1 ELSE 0 END AS iv_exclusions",
        ],
        [],
        {
            "iv_attachment_turn": request.turn_id,
            "iv_attachment_kind": CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
            "iv_exclusion_kind": RESTORED_DELETION_EVENT,
        },
    )
    # Materialize the scalar witness owner once; do not evaluate its EXISTS
    # predicates against every unrelated payload row in the joined result.
    witness = (
        [
            "iv_witness_data AS (SELECT "
            + ",".join(witness[2])
            + (" FROM dual" if dialect == "oracle" else "")
            + ")"
        ],
        witness[1],
        [f"iv_proof.{name} AS {name}" for name in ("iv_attachments", "iv_transition", "iv_exclusions")],
        ["LEFT JOIN iv_witness_data iv_proof ON k.record_role='iv_witness'"],
        witness[4],
    )
    return (
        *_parts(request if parents_request is None else parents_request, dialect,
                include_moves=parents_request is not None),
        sources,
        projection,
        turn_graph_parts(dialect=dialect, turn_id=request.turn_id),
        identity_parts(),
        challenges,
        *private_invocation_parts(request, dialect=dialect, ownership_columns=ownership_columns),
        witness,
    )
