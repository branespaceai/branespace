from __future__ import annotations

from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.services.branes.service import BraneRegistryService


def skill_provenance_recorder(*, connection, transactions, run_id: str, actor_id: str):
    events = SQLiteEventStore(connection)
    branes = BraneRegistryService(
        branes=SQLiteBraneStore(connection),
        relations=SQLiteRelationStore(connection),
        events=events,
        transactions=transactions,
    )
    bindings = {}

    def record(kind, payload):
        with transactions.transaction() as scope:
            key = payload.get("skill_id", "catalog")
            brane_id = bindings.get(key)
            if brane_id is None:
                brane = branes.create_brane_in_current_transaction(
                    scope=scope,
                    brane_type="core.agent.skill_catalog"
                    if kind == "catalog"
                    else "core.agent.skill_binding",
                    actor_id=actor_id,
                )
                brane_id = brane.id
                branes.create_relation_in_current_transaction(
                    scope=scope,
                    relation_type="agent_run.skill_context",
                    actor_id=actor_id,
                    participants=(
                        RelationParticipant("run", RelationTargetType.RUN, run_id, 1),
                        RelationParticipant("skill_context", RelationTargetType.BRANE, brane_id, 2),
                    ),
                )
            events.append(
                event_type=f"agent_run.skill_{kind}.v1",
                actor_id=actor_id,
                source="kernel.agent_skills",
                payload={"schema_version": 1, "run_id": run_id, "brane_id": brane_id, **payload},
            )
        bindings[key] = brane_id

    return record
