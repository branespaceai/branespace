"""Exact projection/canonical-lineage agreement for routing Profiles."""

import json
from contextlib import nullcontext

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
    def __init__(self, connection):
        self._connection = connection

    def _snapshot(self):
        return (
            nullcontext()
            if self._connection.in_transaction
            else sqlite_read_snapshot(self._connection)
        )

    def get(self, profile_id):
        with self._snapshot():
            validate_preset_id(profile_id)
            row = self._connection.execute(
                "SELECT record_json FROM routing_profiles WHERE profile_id = ?", (profile_id,)
            ).fetchone()
            canonical = self._canonical(profile_id)
            projected = (
                None
                if row is None
                else RoutingProfileRecord.from_payload(json.loads(row["record_json"]))
            )
            if projected != canonical:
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
        if self._canonical(record.profile_id) != record:
            raise ValueError("Routing Profile projection requires its exact canonical event.")
        self._connection.execute(
            "INSERT INTO routing_profiles(profile_id,revision,status,record_json) VALUES(?,?,?,?) "
            "ON CONFLICT(profile_id) DO UPDATE SET revision=excluded.revision, "
            "status=excluded.status,record_json=excluded.record_json",
            (
                record.profile_id,
                record.revision,
                record.status.value,
                json.dumps(
                    record.payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True
                ),
            ),
        )

    def list_records(self, *, limit, after_profile_id=None, include_deleted=False):
        if type(limit) is not int or not 1 <= limit <= 101 or type(include_deleted) is not bool:
            raise ValueError("Invalid routing Profile page size.")
        if after_profile_id is not None:
            validate_preset_id(after_profile_id)
        result, after = [], after_profile_id or ""
        with self._snapshot():
            while len(result) < limit:
                rows = self._connection.execute(
                    "SELECT profile_id FROM (SELECT profile_id FROM routing_profiles UNION "
                    "SELECT json_extract(payload_json,'$.profile_id') AS profile_id FROM events WHERE source=?) "
                    "WHERE profile_id IS NULL OR typeof(profile_id)<>'text' OR profile_id>? COLLATE BINARY "
                    "ORDER BY profile_id COLLATE BINARY LIMIT 101",
                    (ROUTING_PROFILE_EVENT_SOURCE, after),
                ).fetchall()
                if not rows:
                    break
                for row in rows:
                    after = validate_preset_id(row["profile_id"])
                    record = self.get(after)
                    if record is None:
                        raise ValueError("Routing Profile canonical inventory is invalid.")
                    if include_deleted or record.status.value == "active":
                        result.append(record)
                        if len(result) == limit:
                            break
            return tuple(result)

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
