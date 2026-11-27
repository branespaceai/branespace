"""Exact projection/canonical-lineage agreement for routing Profiles."""

import json
from contextlib import nullcontext

from branespace.data_layer.common.agent_custody.routing_profiles.access import RoutingAccess
from branespace.data_layer.common.agent_custody.routing_profiles.current import (
    RoutingCurrentProjection,
)
from branespace.data_layer.sqlite.agents.routing_presets.fields import RoutingProfileFields
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.agents.presets.composition_presets import (
    validate_preset_id,
)
from branespace.kernel.domain.agents.presets.routing_presets import (
    ROUTING_PROFILE_EVENT_SOURCE,
    RoutingProfileRecord,
)
from branespace.kernel.services.composition_presets.routing import (
    validate_routing_profile_transition,
)


class SQLiteRoutingProfileStore:
    def __init__(self, connection, *, transactions=None):
        self._connection = connection
        self._transactions = transactions
        self._fields = RoutingProfileFields(connection)
        access = RoutingAccess(connection, "sqlite")
        self._current = RoutingCurrentProjection(
            connection,
            self._fields,
            dialect="sqlite",
            read=access.read,
            execute=access.write,
            event=access.event,
        )

    def _snapshot(self):
        return (
            nullcontext()
            if self._connection.in_transaction
            else sqlite_read_snapshot(self._connection, transactions=self._transactions)
        )

    def get(self, profile_id):
        with self._snapshot():
            return self._current.read_in_session(self, profile_id)

    def audit(self, profile_id):
        """Explicitly validate all superseded revisions and current projection."""
        with self._snapshot():
            validate_preset_id(profile_id)
            projected = self._fields.read(profile_id)
            canonical = self._canonical(profile_id)
            if projected != canonical or self._current.get(profile_id) != canonical:
                raise ValueError("Routing Profile canonical projection disagrees.")
            return canonical

    def _canonical(self, profile_id, until_sequence=None):
        canonical = None
        for event in self._connection.execute(
            "SELECT sequence,event_type,payload_json FROM events WHERE source=? "
            "AND json_extract(payload_json,'$.profile_id')=? AND (? IS NULL OR sequence<=?) ORDER BY sequence",
            (ROUTING_PROFILE_EVENT_SOURCE, profile_id, until_sequence, until_sequence),
        ):
            payload = json.loads(event["payload_json"])
            canonical = validate_routing_profile_transition(
                profile_id, canonical, event_type=event["event_type"], payload=payload
            )
        return canonical

    def save(self, record):
        if not self._connection.in_transaction:
            raise ValueError("Routing Profile projection requires a transaction.")
        if type(record) is not RoutingProfileRecord:
            raise ValueError("Invalid routing Profile record.")
        self._current.save(record)

    def list_records(self, *, limit, after_profile_id=None, include_deleted=False):
        with self._snapshot():
            return self._current.list_records(
                limit=limit, after_profile_id=after_profile_id, include_deleted=include_deleted
            )

    def record_at_event(self, event_id):
        with self._snapshot():
            row = self._connection.execute(
                "SELECT sequence,event_type,payload_json FROM events WHERE id=? AND source=?",
                (event_id, ROUTING_PROFILE_EVENT_SOURCE),
            ).fetchone()
            if row is None:
                raise ValueError("Routing Profile command receipt is unavailable.")
            payload = json.loads(row["payload_json"])
            record = self._canonical(payload["profile_id"], row["sequence"])
            if record is None or record != RoutingProfileRecord.from_payload(payload["record"]):
                raise ValueError("Routing Profile historical receipt is invalid.")
            return record

    def event_for_revision(self, profile_id, revision):
        with self._snapshot():
            row = self._connection.execute(
                "SELECT id,sequence FROM events WHERE source=? AND "
                "json_extract(payload_json,'$.profile_id')=? AND "
                "json_extract(payload_json,'$.record.revision')=? ORDER BY sequence DESC LIMIT 1",
                (ROUTING_PROFILE_EVENT_SOURCE, profile_id, revision),
            ).fetchone()
            if row is None or self.record_at_event(row["id"]).revision != revision:
                raise ValueError("Routing Profile receipt is unavailable.")
            return row["id"], row["sequence"]
