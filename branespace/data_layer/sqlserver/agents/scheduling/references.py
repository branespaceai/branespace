"""Native content-free scheduling references; live targets or exact tombstones."""

from branespace.data_layer.sqlserver.database.statements import execute, row, rows
from branespace.kernel.domain.agents.scheduling.records import Schedule, ScheduleConflict
from branespace.kernel.domain.agents.scheduling.references import (
    require_conversation_reference,
    require_turn_reference,
)


class ScheduledReferences:
    def __init__(self, connection, events):
        self.db, self.events = connection, events

    def _row(self, sql, params=()):
        return row(self.db, sql, params)

    def _rows(self, sql, params=()):
        return rows(self.db, sql, params)

    def _execute(self, sql, params=()):
        execute(self.db, sql, params)

    def _deletion(self, session_id):
        return self._row(
            "SELECT * FROM private_conversation_deletions WHERE conversation_id = %(1)s",
            (session_id,),
        )

    def conversation(self, session_id):
        record = self._row(
            "SELECT * FROM scheduled_conversation_refs WHERE conversation_id = %(1)s", (session_id,)
        )
        if record is None:
            raise ScheduleConflict("Scheduled conversation reference is missing.")
        tombstone = self._deletion(session_id) if record["deletion_event_id"] else None
        require_conversation_reference(
            record,
            creation=self.events.get_event(record["creation_event_id"]),
            tombstone=tombstone,
            ownership=None
            if tombstone is None
            else self.events.get_event(tombstone["ownership_event_id"]),
            deletion=None
            if tombstone is None
            else self.events.get_event(tombstone["deletion_event_id"]),
        )
        return record

    def require(self, value):
        session_id = value.conversation_id if type(value) is Schedule else value.session_id
        if session_id is None:
            return False
        conversation = self.conversation(session_id)
        deleted = conversation["deletion_event_id"] is not None
        if type(value) is not Schedule:
            if deleted and value.state in {"claimed", "running"}:
                raise ScheduleConflict(
                    "An active occurrence cannot reference a deleted conversation."
                )
            if value.turn_id is not None:
                record = self._row(
                    "SELECT * FROM scheduled_turn_refs WHERE turn_id = %(1)s", (value.turn_id,)
                )
                if record is None:
                    raise ScheduleConflict("Scheduled turn reference is missing.")
                require_turn_reference(
                    record,
                    conversation,
                    accepted=self.events.get_event(record["accepted_event_id"]),
                    deletion=self.events.get_event(record["deletion_event_id"])
                    if deleted
                    else None,
                )
        return deleted

    def ensure(self, value):
        # Projection rebuilding derives both live and deleted identities from
        # their original canonical facts. It never resurrects live graph nodes.
        session_id = value.conversation_id if type(value) is Schedule else value.session_id
        if session_id is None:
            return
        existing = self._row(
            "SELECT * FROM scheduled_conversation_refs WHERE conversation_id = %(1)s", (session_id,)
        )
        if existing is None:
            tombstone = self._deletion(session_id)
            if tombstone is None:
                live = self._row(
                    "SELECT b.source_event_id FROM branes b JOIN conversation_agent_sessions s "
                    "ON s.conversation_id = b.id WHERE b.id = %(1)s",
                    (session_id,),
                )
                if live is None:
                    raise ScheduleConflict("Scheduled conversation is unavailable.")
                source, live_id, deletion_id = live["source_event_id"], session_id, None
            else:
                source, live_id, deletion_id = (
                    tombstone["conversation_event_id"],
                    None,
                    tombstone["deletion_event_id"],
                )
            self._execute(
                "INSERT INTO scheduled_conversation_refs "
                "(conversation_id, creation_event_id, live_conversation_id, deletion_event_id) "
                "VALUES (%(1)s, %(2)s, %(3)s, %(4)s)",
                (session_id, source, live_id, deletion_id),
            )
        conversation = self.conversation(session_id)
        if type(value) is Schedule or value.turn_id is None:
            return
        existing = self._row(
            "SELECT * FROM scheduled_turn_refs WHERE turn_id = %(1)s", (value.turn_id,)
        )
        if existing is None:
            facts = self._rows(
                "SELECT id FROM events WHERE event_type = 'kernel.conversation.turn.accepted' "
                "AND JSON_VALUE(payload_json, '$.turn_id') = %(1)s",
                (value.turn_id,),
            )
            if len(facts) != 1:
                raise ScheduleConflict("Scheduled turn acceptance is unavailable.")
            deleted = conversation["deletion_event_id"]
            self._execute(
                "INSERT INTO scheduled_turn_refs "
                "(turn_id, conversation_id, accepted_event_id, live_turn_id, deletion_event_id) "
                "VALUES (%(1)s, %(2)s, %(3)s, %(4)s, %(5)s)",
                (
                    value.turn_id,
                    session_id,
                    facts[0]["id"],
                    None if deleted else value.turn_id,
                    deleted,
                ),
            )
            existing = self._row(
                "SELECT * FROM scheduled_turn_refs WHERE turn_id = %(1)s", (value.turn_id,)
            )
        require_turn_reference(
            existing,
            conversation,
            accepted=self.events.get_event(existing["accepted_event_id"]),
            deletion=self.events.get_event(existing["deletion_event_id"])
            if existing["deletion_event_id"]
            else None,
        )

    def retire(self, session_id, deletion_event_id):
        tombstone = self._deletion(session_id)
        if tombstone is None or tombstone["deletion_event_id"] != deletion_event_id:
            raise ScheduleConflict("Exact conversation deletion is required.")
        # Validate the retained facts even for a conversation without schedules.
        require_conversation_reference(
            dict(
                conversation_id=session_id,
                creation_event_id=tombstone["conversation_event_id"],
                live_conversation_id=None,
                deletion_event_id=deletion_event_id,
            ),
            creation=self.events.get_event(tombstone["conversation_event_id"]),
            tombstone=tombstone,
            ownership=self.events.get_event(tombstone["ownership_event_id"]),
            deletion=self.events.get_event(deletion_event_id),
        )
        conversation = self._row(
            "SELECT * FROM scheduled_conversation_refs WHERE conversation_id = %(1)s",
            (session_id,),
        )
        if conversation is not None:
            self.conversation(session_id)
            for record in self._rows(
                "SELECT * FROM scheduled_turn_refs WHERE conversation_id = %(1)s",
                (session_id,),
            ):
                require_turn_reference(
                    record,
                    conversation,
                    accepted=self.events.get_event(record["accepted_event_id"]),
                    deletion=self.events.get_event(record["deletion_event_id"])
                    if record["deletion_event_id"]
                    else None,
                )
        self._execute(
            "UPDATE scheduled_turn_refs SET live_turn_id = NULL, deletion_event_id = %(1)s "
            "WHERE conversation_id = %(2)s",
            (deletion_event_id, session_id),
        )
        self._execute(
            "UPDATE scheduled_conversation_refs SET live_conversation_id = NULL, deletion_event_id = %(1)s "
            "WHERE conversation_id = %(2)s",
            (deletion_event_id, session_id),
        )
