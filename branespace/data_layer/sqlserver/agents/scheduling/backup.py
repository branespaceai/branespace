"""Validate retained scheduled instructions inside the native database snapshot."""

from uuid import UUID, uuid5

from branespace.data_layer.sqlserver.agents.inputs.content import (
    SQLServerManagedInputContentStore,
)
from branespace.data_layer.sqlserver.agents.scheduling.store import SQLServerScheduleStore
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.kernel.domain.agents.scheduling.records import (
    SCHEDULE_DEFINITION_CONTENT_SCHEMA_ID,
    Schedule,
    ScheduleConflict,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceOwnership
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


def capture_schedule_object_relations(snapshot, *, transactions, content_store, ownership, limit):
    """Account for every historical definition without loading plugins or file bytes."""
    snapshot.require_active()
    connection = snapshot._connection
    rows = native_rows(
        connection,
        "SELECT id FROM events WHERE event_type='kernel.scheduling.definition' "
        "UNION SELECT definition_id AS id FROM scheduled_task_definitions ORDER BY id "
        "OFFSET 0 ROWS FETCH NEXT %(1)s ROWS ONLY",
        (limit + 1,),
    )
    if len(rows) > limit:
        raise CoreStorageUnavailable("Backup exceeds its schedule provenance limit.")
    models = SQLServerManagedInputContentStore(
        connection,
        transactions,
        content=content_store,
        presets=None,
        require_readable=snapshot.require_active,
    )
    store = SQLServerScheduleStore(
        connection,
        transactions,
        content=content_store,
        models=models,
        require_readable=snapshot.require_active,
    )
    result, parents = set(), {}
    try:
        for row in rows:
            snapshot.require_active()
            definition_id = row["id"]
            definition = store.definition(definition_id)
            schedule_id, object_id = definition["schedule_id"], definition["content_object_id"]
            fact = store.events.get_event(definition_id)
            name = "definition:" + definition_id
            relation_id = str(uuid5(UUID(schedule_id), name))
            relation = store._relations.get_relation(relation_id)
            if relation is None:
                raise ScheduleConflict("Schedule content relation is unavailable.")
            state_fact = store._event(relation.source_event_id, "schedule")
            state = Schedule(**state_fact.payload)
            if (
                state.schedule_id != schedule_id
                or state.definition_id != definition_id
                or state_fact.sequence <= fact.sequence
            ):
                raise ScheduleConflict("Schedule content provenance differs.")
            store._require_relation(state, name, "content", object_id, object_target=True)
            if schedule_id not in parents:
                if store.get(schedule_id) is None:
                    raise ScheduleConflict("Schedule projection is unavailable.")
                brane = store._branes.get_brane(schedule_id)
                creation = store.events.get_event(brane.source_event_id)
                owner_row = native_row(
                    connection,
                    "SELECT * FROM resource_ownerships WHERE resource_id=%(1)s",
                    (schedule_id,),
                )
                if owner_row is None:
                    raise ScheduleConflict("Schedule has no private owner.")
                owner = ResourceOwnership(**dict(owner_row))
                ownership.require_private_scope(
                    PrincipalScope(owner.principal_id, owner.private_space_id)
                )
                ownership._require_ownership_fact(owner)
                parents[schedule_id] = creation.sequence
            if parents[schedule_id] >= fact.sequence:
                raise ScheduleConflict("Schedule content precedes its parent.")
            # The normalized fields and retained canonical encoding must agree.
            # Both are in the DB archive; neither is a physical artifact.
            value = store.definition_content(definition_id)
            raw = content_store.read(
                brane_id=schedule_id,
                schema_id=SCHEDULE_DEFINITION_CONTENT_SCHEMA_ID,
                object_id=ObjectId(object_id),
                max_bytes=65_536,
            )
            if raw != canonical_json_bytes(value):
                raise ScheduleConflict("Schedule database content differs from its fields.")
            result.add(relation_id)
    except (
        ScheduleConflict,
        ObjectNotFoundError,
        ObjectStoreIntegrityError,
        ValueError,
        KeyError,
        TypeError,
    ):
        raise CoreStorageUnavailable("Backup schedule database content is invalid.") from None
    snapshot.require_active()
    return frozenset(result)
