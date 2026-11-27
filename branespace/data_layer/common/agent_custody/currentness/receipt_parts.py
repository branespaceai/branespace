"""Bounded canonical occurrences and reverse edges for one model Move receipt."""

from branespace.data_layer.common.agent_custody.currentness.parents import _FIELDS
from branespace.data_layer.common.agent_custody.turns.graph import (
    _EVENT_FIELDS,
    _PARTICIPANT_FIELDS,
    _RELATION_FIELDS,
    _Native,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)

EVENT_GROUPS = {
    "selection": (
        SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
        AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    ),
    "started": (MODEL_INVOCATION_STARTED_EVENT_TYPE,),
    "terminal": (
        MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
        MODEL_INVOCATION_FAILED_EVENT_TYPE,
        MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    ),
    "trace": (CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,),
}


def receipt_parts(request, *, dialect):
    native = _Native(dialect)
    bind, table = native.bind, native.table

    def bounded(sql, limit):
        if dialect == "sqlserver":
            if sql.startswith("SELECT DISTINCT "):
                return sql.replace("SELECT DISTINCT ", f"SELECT DISTINCT TOP ({limit}) ", 1)
            return sql.replace("SELECT ", f"SELECT TOP ({limit}) ", 1)
        return sql + (
            f" FETCH FIRST {limit} ROWS ONLY" if dialect == "oracle" else f" LIMIT {limit}"
        )

    def part(role, ctes, source, fields, key, position, values, *, condition=""):
        alias = "mr_" + role
        return (
            ctes,
            [
                f"SELECT '{role}' AS record_role,{key} AS record_key,{position} AS record_position "
                f"FROM {source}"
            ],
            [f"{alias}.{name} AS {alias}_{name}" for name in fields],
            [
                f"LEFT JOIN {source} {alias} ON k.record_role='{role}' AND {alias}.{key}=k.record_key"
                + condition
            ],
            values,
        )

    parts = []
    for role, source, key, selected in (
        ("job", "jobs", "id", request.job_id),
        ("run", "runs", "id", request.run_id),
        ("move", "moves", "run_id", request.run_id),
    ):
        name, parameter = "mr_" + role + "_rows", "mr_" + role + "_id"
        query = f"SELECT * FROM {table(source)} WHERE {key}={bind(parameter)}"
        if role == "move":
            query = bounded(query + " ORDER BY sequence", len(request.expected_moves) + 1)
        parts.append(
            part(
                role,
                [name + " AS (" + query + ")"],
                name,
                _FIELDS[role],
                "id",
                "sequence" if role == "move" else "0",
                {parameter: selected},
            )
        )

    for role, kinds in EVENT_GROUPS.items():
        if (not request.settled and role in ("terminal", "trace")) or (
            request.settled and role == "selection"
        ):
            continue
        name, parameter = "mr_" + role + "_rows", "mr_" + role + "_id"
        values = {f"mr_{role}_kind_{i}": value for i, value in enumerate(kinds)}
        kind_sql = ",".join(bind(key) for key in values)
        values[parameter] = request.move_id if role == "selection" else request.invocation_id
        predicate = native.match(
            "move_id" if role == "selection" else "invocation_id", value=bind(parameter)
        )
        query = bounded(
            f"SELECT e.* FROM {table('events')} e WHERE e.event_type IN ({kind_sql}) "
            f"AND ({predicate}) ORDER BY e.sequence",
            3 if role == "selection" else 2,
        )
        parts.append(
            part(
                role, [name + " AS (" + query + ")"], name, _EVENT_FIELDS, "id", "sequence", values
            )
        )

    if request.settled:
        ctes, values, links = [], {"mr_relation_kind": AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE}, []
        for index, (kind, identity) in enumerate(request.targets):
            name = f"mr_target_{index}"
            values[name + "_type"], values[name + "_id"] = kind, identity
            join = "CROSS JOIN" if dialect == "sqlite" else "JOIN"
            query = bounded(
                f"SELECT DISTINCT r.id FROM {table('relation_participants')} p "
                f"{join} {table('relations')} r ON r.id=p.relation_id "
                f"WHERE p.target_type={bind(name + '_type')} AND p.target_id={bind(name + '_id')} "
                f"AND r.relation_type={bind('mr_relation_kind')} ORDER BY r.id",
                2,
            )
            ctes.append(name + " AS (" + query + ")")
            links.append(f"SELECT id,{index} AS target_position FROM {name}")
        ctes.extend(
            (
                "mr_links AS (" + " UNION ALL ".join(links) + ")",
                f"mr_relations AS (SELECT r.* FROM {table('relations')} r "
                "WHERE r.id IN (SELECT id FROM mr_links))",
                "mr_members AS (SELECT p.*,ROW_NUMBER() OVER (PARTITION BY p.relation_id ORDER BY p.position) "
                f"AS member_ordinal FROM {table('relation_participants')} p "
                "JOIN mr_relations r ON r.id=p.relation_id)",
                "mr_participants AS (SELECT * FROM mr_members WHERE member_ordinal<=6)",
            )
        )
        parts.extend(
            (
                part(
                    "link",
                    ctes,
                    "mr_links",
                    ("id", "target_position"),
                    "id",
                    "target_position",
                    values,
                    condition=" AND mr_link.target_position=k.record_position",
                ),
                part("relation", [], "mr_relations", _RELATION_FIELDS, "id", "0", {}),
                part(
                    "participant",
                    [],
                    "mr_participants",
                    _PARTICIPANT_FIELDS,
                    "relation_id",
                    "member_ordinal",
                    {},
                    condition=" AND mr_participant.member_ordinal=k.record_position",
                ),
            )
        )
    return tuple(parts)
