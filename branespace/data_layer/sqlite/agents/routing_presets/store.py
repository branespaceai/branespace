"""Exact projection/canonical-lineage agreement for routing Profiles."""

import json

from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetStatus,
    validate_command_origin,
    validate_preset_id,
)
from branespace.kernel.domain.agents.presets.routing_presets import (
    ROUTING_PROFILE_EVENT_PREFIX,
    ROUTING_PROFILE_EVENT_SOURCE,
    ROUTING_PROFILE_FAMILY,
    RoutingProfileRecord,
)


class SQLiteRoutingProfileStore:
    def __init__(self, connection):
        self._connection = connection

    def get(self, profile_id):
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
            if (
                set(payload)
                != {"family", "profile_id", "previous_revision", "command_origin", "record"}
                or payload["family"] != ROUTING_PROFILE_FAMILY
                or payload["profile_id"] != profile_id
            ):
                raise ValueError("Routing Profile canonical event is invalid.")
            validate_command_origin(payload["command_origin"])
            record = RoutingProfileRecord.from_payload(payload["record"])
            kind = event["event_type"]
            if record.profile_id != profile_id or kind not in {
                ROUTING_PROFILE_EVENT_PREFIX + value for value in ("created", "replaced", "deleted")
            }:
                raise ValueError("Routing Profile canonical identity is invalid.")
            if canonical is None:
                if (
                    kind != ROUTING_PROFILE_EVENT_PREFIX + "created"
                    or payload["previous_revision"] is not None
                    or record.status is not AgentRunCompositionPresetStatus.ACTIVE
                    or record.created_at != record.updated_at
                ):
                    raise ValueError("Routing Profile creation lineage is invalid.")
            elif (
                kind == ROUTING_PROFILE_EVENT_PREFIX + "created"
                or canonical.status is not AgentRunCompositionPresetStatus.ACTIVE
                or payload["previous_revision"] != canonical.revision
                or record.revision == canonical.revision
                or record.created_at != canonical.created_at
                or record.updated_at < canonical.updated_at
                or (
                    kind.endswith("deleted")
                    != (record.status is AgentRunCompositionPresetStatus.DELETED)
                )
                or (kind.endswith("deleted") and record.document != canonical.document)
            ):
                raise ValueError("Routing Profile transition lineage is invalid.")
            canonical = record
        return canonical

    def save(self, record):
        if type(record) is not RoutingProfileRecord:
            raise ValueError("Invalid routing Profile record.")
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
        if type(limit) is not int or not 1 <= limit <= 101:
            raise ValueError("Invalid routing Profile page size.")
        if after_profile_id is not None:
            validate_preset_id(after_profile_id)
        rows = self._connection.execute(
            "SELECT profile_id FROM routing_profiles WHERE (? OR status='active') "
            "AND (? IS NULL OR profile_id>?) ORDER BY profile_id LIMIT ?",
            (include_deleted, after_profile_id, after_profile_id, limit),
        ).fetchall()
        return tuple(self.get(row["profile_id"]) for row in rows)

    def record_at_event(self, event_id):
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
        row = self._connection.execute(
            "SELECT id,sequence FROM events WHERE source=? AND "
            "json_extract(payload_json,'$.profile_id')=? AND "
            "json_extract(payload_json,'$.record.revision')=? ORDER BY sequence DESC LIMIT 1",
            (ROUTING_PROFILE_EVENT_SOURCE, profile_id, revision),
        ).fetchone()
        if row is None or self.record_at_event(row["id"]).revision != revision:
            raise ValueError("Routing Profile receipt is unavailable.")
        return row["id"], row["sequence"]
