"""Set acquisition and pure proof of the existing schedule graph invariants."""

import hashlib
import json
from uuid import UUID, uuid5

from branespace.data_layer.common.agent_custody.scheduling.native import chunks
from branespace.kernel.domain.agents.scheduling.records import (
    SOURCE,
    Occurrence,
    Schedule,
    ScheduleConflict,
)
from branespace.kernel.domain.agents.scheduling.references import (
    require_conversation_reference,
    require_turn_reference,
)
from branespace.kernel.domain.governance.identity import ResourceOwnership
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.services.branes.identity_facts import require_brane_fact


def _event(events, event_id, kind):
    event = events.get(event_id)
    if (
        event is None
        or event.source != SOURCE
        or event.event_type != SOURCE + "." + kind
        or event.actor_id != "local.node.operator"
    ):
        raise ScheduleConflict("Schedule canonical authority is invalid.")
    return event


def _ownership(reader, principal, ids):
    if reader.engine == "sqlite":
        from branespace.data_layer.sqlite.runtime.exclusions import excluded_conversation_ids
        from branespace.data_layer.sqlite.substrate.identity.ownership import (
            SQLiteResourceOwnershipStore as Store,
        )
    elif reader.engine == "postgresql":
        from branespace.data_layer.postgresql.governance.identity.resource_ownership import (
            PostgreSQLResourceOwnershipStore as Store,
        )
        from branespace.data_layer.postgresql.runtime.exclusions import excluded_conversation_ids
    elif reader.engine == "mysql":
        from branespace.data_layer.mysql.governance.identity.ownership import (
            MySQLResourceOwnershipStore as Store,
        )
        from branespace.data_layer.mysql.runtime.exclusions import excluded_conversation_ids
    elif reader.engine == "oracle":
        from branespace.data_layer.oracle.governance.identity.ownership import (
            OracleResourceOwnershipStore as Store,
        )
        from branespace.data_layer.oracle.runtime.exclusions import excluded_conversation_ids
    else:
        from branespace.data_layer.sqlserver.governance.identity.ownership import (
            SQLServerResourceOwnershipStore as Store,
        )
        from branespace.data_layer.sqlserver.runtime.exclusions import excluded_conversation_ids
    owner = Store(reader.connection, transactions=reader.store._transactions)
    owner.require_private_scope(principal)
    if set(ids).intersection(
        excluded_conversation_ids(reader.connection, reader.store._transactions)
    ):
        raise ScheduleConflict("Schedule collection contains an excluded resource.")
    records = reader.selected(
        "resource_ownerships",
        "resource_id",
        ids,
        extra=f" AND t.principal_id={reader.bind('principal')} AND t.private_space_id={reader.bind('space')}",
        parameters={"principal": principal.principal_id, "space": principal.private_space_id},
    )
    ownerships = tuple(ResourceOwnership(**row) for row in records)
    if {value.resource_id for value in ownerships} != set(ids):
        raise ScheduleConflict("Scheduled task authority is unavailable.")
    for batch in chunks(ownerships):
        owner._require_ownership_facts(batch)


class ScheduleGraph:
    """Private owner evidence. No SQL is issued by the validation methods below."""

    def __init__(self, reader, principal, schedule_ids, occurrence_ids):
        self.reader = reader
        self.rows, self.values, self.heads = {}, {}, {}
        for kind, ids, table, key, cls in (
            ("schedule", schedule_ids, "scheduled_tasks", "schedule_id", Schedule),
            ("occurrence", occurrence_ids, "scheduled_occurrences", "occurrence_id", Occurrence),
        ):
            for row in reader.selected(table, key, ids):
                self.rows[row[key]] = row
                self.values[row[key]] = cls(
                    **{field: row[field] for field in cls.__dataclass_fields__}
                )
            for head in reader.selected(
                "scheduled_current_events",
                "record_id",
                ids,
                extra=f" AND t.kind={reader.bind('kind')}",
                parameters={"kind": kind},
            ):
                expected_key = (
                    json.dumps(head["record_id"], separators=(",", ":"))
                    if reader.engine == "sqlite"
                    else hashlib.sha256(("1:" + head["record_id"]).encode()).digest()
                    if reader.engine == "postgresql"
                    else head["record_id"]
                )
                if head["record_key"] != expected_key or head["record_id"] in self.heads:
                    raise ScheduleConflict("Schedule canonical coordinate differs.")
                self.heads[head["record_id"]] = head
        all_ids = set(schedule_ids) | set(occurrence_ids)
        if set(self.rows) != all_ids or set(self.heads) != all_ids:
            raise ScheduleConflict("Schedule projection does not match canonical state.")
        self.branes = reader.branes(all_ids)
        definition_ids = {value.definition_id for value in self.values.values()}
        self.definitions = {
            row["definition_id"]: row
            for row in reader.selected(
                "scheduled_task_definitions",
                "definition_id",
                definition_ids,
            )
        }
        if set(self.definitions) != definition_ids:
            raise ScheduleConflict("Schedule definition is unavailable.")
        conversation_ids = {
            value.conversation_id if type(value) is Schedule else value.session_id
            for value in self.values.values()
        } - {None}
        turn_ids = {
            value.turn_id for value in self.values.values() if type(value) is Occurrence
        } - {None}
        self.conversations = {
            row["conversation_id"]: row
            for row in reader.selected(
                "scheduled_conversation_refs",
                "conversation_id",
                conversation_ids,
            )
        }
        self.turns = {
            row["turn_id"]: row
            for row in reader.selected("scheduled_turn_refs", "turn_id", turn_ids)
        }
        deleted_ids = {
            key for key, row in self.conversations.items() if row["deletion_event_id"] is not None
        }
        self.deletions = {
            row["conversation_id"]: row
            for row in reader.selected(
                "private_conversation_deletions",
                "conversation_id",
                deleted_ids,
            )
        }
        relation_ids = set()
        for key, value in self.values.items():
            names = (
                ("definition:" + value.definition_id,) if type(value) is Schedule else ("schedule",)
            )
            if type(value) is Occurrence and value.session_id not in deleted_ids:
                names += tuple(
                    name for name in ("session_id", "turn_id") if getattr(value, name) is not None
                )
            relation_ids.update(str(uuid5(UUID(key), name)) for name in names)
        self.relations = reader.relations(relation_ids)
        event_ids = definition_ids | {row["latest_event_id"] for row in self.rows.values()}
        event_ids.update(
            value.source_event_id for value in (*self.branes.values(), *self.relations.values())
        )
        event_ids.update(
            row[name]
            for row in self.conversations.values()
            for name in ("creation_event_id", "deletion_event_id")
            if row[name] is not None
        )
        event_ids.update(
            row[name]
            for row in self.turns.values()
            for name in ("accepted_event_id", "deletion_event_id")
            if row[name] is not None
        )
        event_ids.update(
            row[name]
            for row in self.deletions.values()
            for name in ("conversation_event_id", "ownership_event_id", "deletion_event_id")
        )
        self.events = reader.events(event_ids)
        cutoff = reader.read(
            f"SELECT MAX(sequence) AS cutoff FROM {reader.table('events')} "
            "WHERE event_type='kernel.storage.history_transitioned.v1' ORDER BY cutoff",
            {},
            limit=1,
        )
        self.cutoff = cutoff[0]["cutoff"]
        self.crossed = {}
        if occurrence_ids and self.cutoff is not None:
            for row in reader.selected(
                "scheduled_occurrences",
                "occurrence_id",
                occurrence_ids,
                columns="t.occurrence_id,(SELECT MAX(h.sequence) FROM "
                + reader.table("events")
                + " h WHERE h.event_type='kernel.storage.history_transitioned.v1' "
                "AND h.sequence>d.sequence AND h.sequence<=e.sequence) AS crossed",
                joins=f"JOIN {reader.table('events')} d ON d.id=t.definition_id "
                f"JOIN {reader.table('events')} e ON e.id=t.latest_event_id",
            ):
                self.crossed[row["occurrence_id"]] = row["crossed"]
            if set(self.crossed) != set(occurrence_ids):
                raise ScheduleConflict("Scheduled occurrence history is unavailable.")
        # Definition ownership is checked even for historical occurrences whose
        # current parent is outside the selected due page.
        owner_ids = all_ids | {row["schedule_id"] for row in self.definitions.values()}
        _ownership(reader, principal, owner_ids)
        self.deleted = {}
        for key in self.values:
            self._require_value(key)

    def _require_definition(self, definition_id):
        row = self.definitions[definition_id]
        value = {name: row[name] for name in ("schedule_id", "content_object_id")}
        ObjectId(value["content_object_id"])
        if _event(self.events, definition_id, "definition").payload != value:
            raise ScheduleConflict("Schedule definition does not match canonical state.")
        return value

    def _require_reference(self, value):
        session_id = value.conversation_id if type(value) is Schedule else value.session_id
        if session_id is None:
            return False
        record = self.conversations.get(session_id)
        if record is None:
            raise ScheduleConflict("Scheduled conversation reference is missing.")
        tombstone = self.deletions.get(session_id)
        deleted = require_conversation_reference(
            record,
            creation=self.events.get(record["creation_event_id"]),
            tombstone=tombstone,
            ownership=None
            if tombstone is None
            else self.events.get(tombstone["ownership_event_id"]),
            deletion=self.events.get(record["deletion_event_id"]),
        )
        if type(value) is Occurrence:
            if deleted and value.state in {"claimed", "running"}:
                raise ScheduleConflict(
                    "An active occurrence cannot reference a deleted conversation."
                )
            if value.turn_id is not None:
                turn = self.turns.get(value.turn_id)
                if turn is None:
                    raise ScheduleConflict("Scheduled turn reference is missing.")
                require_turn_reference(
                    turn,
                    record,
                    accepted=self.events.get(turn["accepted_event_id"]),
                    deletion=self.events.get(turn["deletion_event_id"]),
                )
        return deleted

    def _relation(self, value_id, value, name, role, target, *, object_target=False):
        relation = self.relations.get(str(uuid5(UUID(value_id), name)))
        participants = (
            RelationParticipant("source", RelationTargetType.BRANE, value_id, 1),
            RelationParticipant(
                role,
                RelationTargetType.OBJECT if object_target else RelationTargetType.BRANE,
                target,
                2,
            ),
        )
        if (
            relation is None
            or relation.relation_type != "core.scheduled." + role
            or relation.participants != participants
            or relation.schema_version != 1
            or relation.weight != 1.0
        ):
            raise ScheduleConflict("Schedule relation does not match canonical state.")
        kind, key = (
            ("schedule", "schedule_id")
            if type(value) is Schedule
            else ("occurrence", "occurrence_id")
        )
        event = _event(self.events, relation.source_event_id, kind)
        if (
            event.payload.get(key) != value_id
            or event.payload.get("definition_id") != value.definition_id
            or name in {"session_id", "turn_id"}
            and event.payload.get(name) != target
        ):
            raise ScheduleConflict("Schedule relation provenance is invalid.")

    def _require_value(self, value_id):
        value, row, head = self.values[value_id], self.rows[value_id], self.heads[value_id]
        kind = "schedule" if type(value) is Schedule else "occurrence"
        event = _event(self.events, row["latest_event_id"], kind)
        brane = self.branes.get(value_id)
        if head["latest_event_id"] != row["latest_event_id"] or event.payload != value.payload():
            raise ScheduleConflict("Schedule projection does not match canonical state.")
        require_brane_fact(
            brane,
            None if brane is None else self.events.get(brane.source_event_id),
            brane_type="core.scheduled." + kind + ".v1",
        )
        definition = self._require_definition(value.definition_id)
        deleted = self.deleted[value_id] = self._require_reference(value)
        if type(value) is Schedule:
            if definition["schedule_id"] != value_id:
                raise ScheduleConflict("Schedule definition belongs to another task.")
            self._relation(
                value_id,
                value,
                "definition:" + value.definition_id,
                "content",
                definition["content_object_id"],
                object_target=True,
            )
        else:
            first = self.events[value.definition_id]
            if first.sequence >= event.sequence or self.crossed.get(value_id) is not None:
                raise ScheduleConflict("Scheduled occurrence crosses its captured history.")
            self._relation(value_id, value, "schedule", "schedule", definition["schedule_id"])
            for role in ("session_id", "turn_id"):
                target = getattr(value, role)
                if target is not None and not deleted:
                    self._relation(value_id, value, role, role.removesuffix("_id"), target)
