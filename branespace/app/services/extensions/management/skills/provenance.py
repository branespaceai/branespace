from __future__ import annotations

from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.branes.service import BraneRegistryService


def skill_provenance_recorder(
    *,
    storage,
    expected_history: CoreHistoryAdmission,
    run_id: str,
    actor_id: str,
):
    if storage is None or type(expected_history) is not CoreHistoryAdmission:
        raise ValueError("skill_provenance_storage_invalid")
    transactions, events = storage, storage.events
    brane_store, relations = storage.branes, storage.relations

    def require_storage(scope):
        storage.require_participants(scope)
        storage.history.require_current(expected_history)
        if (
            events is not storage.events
            or brane_store is not storage.branes
            or relations is not storage.relations
        ):
            raise ValueError("skill_provenance_storage_changed")

    branes = BraneRegistryService(
        branes=brane_store,
        relations=relations,
        events=events,
        transactions=transactions,
    )
    bindings = {}
    unknown = False

    def record(kind, payload):
        nonlocal unknown
        if unknown:
            raise TransactionOutcomeUnknownError("skill_provenance_outcome_unknown")
        try:
            publish(kind, payload)
        except TransactionOutcomeUnknownError:
            unknown = True
            raise

    def publish(kind, payload):
        with transactions.transaction() as scope:
            require_storage(scope)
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
            require_storage(scope)
        bindings[key] = brane_id

    return record
