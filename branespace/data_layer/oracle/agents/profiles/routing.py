"""Native routing Profile receipts and exact canonical pagination."""

from contextlib import closing

from branespace.data_layer.oracle.database.event_queries import identity_match
from branespace.data_layer.oracle.database.records import project
from branespace.data_layer.oracle.database.snapshots import authority_snapshot, decode, encode
from branespace.data_layer.oracle.database.statements import iter_rows
from branespace.data_layer.oracle.database.statements import row as native_row
from branespace.data_layer.oracle.database.statements import rows as native_rows
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.agents.presets.composition_presets import (
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.presets.routing_presets import (
    ROUTING_PROFILE_EVENT_SOURCE,
    RoutingProfileRecord,
)
from branespace.kernel.services.composition_presets.routing import (
    validate_routing_profile_transition,
)

_PROFILE_ID = "JSON_VALUE(payload_json,'$.profile_id' RETURNING VARCHAR2(39) NULL ON ERROR)"
_PROFILE_KEY = (
    "CASE WHEN JSON_EXISTS(payload_json,'$?(@.profile_id.type() == \"string\")') AND REGEXP_LIKE("
    + _PROFILE_ID
    + ",'^preset_[0-9a-f]{32}$','c') THEN "
    + _PROFILE_ID
    + " END"
)


class OracleRoutingProfileStore:
    def __init__(self, connection, transactions: OracleUnitOfWork):
        self._connection = connection
        self._transactions = transactions

    def get(self, profile_id):
        validate_preset_id(profile_id)
        with authority_snapshot(self._connection, self._transactions):
            row = native_row(
                self._connection,
                "SELECT record_json FROM routing_profiles WHERE profile_id=:1",
                (profile_id,),
            )
            canonical = self._canonical(profile_id)
            projected = (
                None
                if row is None
                else RoutingProfileRecord.from_payload(decode(row["record_json"]))
            )
            if projected != canonical:
                raise ValueError("Routing Profile canonical projection disagrees.")
            return canonical

    def _canonical(self, profile_id, until_sequence=None):
        canonical = None
        with closing(
            iter_rows(
                self._connection,
                "SELECT sequence,event_type,payload_json FROM events WHERE source=:source AND "
                + identity_match("profile_id")
                + " AND (:until_sequence IS NULL OR sequence<=:until_sequence) ORDER BY sequence",
                {
                    "source": ROUTING_PROFILE_EVENT_SOURCE,
                    "profile_id": profile_id,
                    "until_sequence": until_sequence,
                },
            )
        ) as facts:
            for event in facts:
                canonical = validate_routing_profile_transition(
                    profile_id,
                    canonical,
                    event_type=event["event_type"],
                    payload=decode(event["payload_json"]),
                )
        return canonical

    def save(self, record):
        self._transactions.require_writable(self._connection)
        if type(record) is not RoutingProfileRecord:
            raise ValueError("Invalid routing Profile record.")
        if self._canonical(record.profile_id) != record:
            raise ValueError("Routing Profile projection requires its exact canonical event.")
        project(
            self._connection,
            self._transactions,
            "routing_profiles",
            {
                "profile_id": record.profile_id,
                "revision": record.revision,
                "status": record.status.value,
                "record_json": encode(record.payload),
            },
            keys=("profile_id",),
        )

    def list_records(self, *, limit, after_profile_id=None, include_deleted=False):
        if type(limit) is not int or not 1 <= limit <= 101 or type(include_deleted) is not bool:
            raise ValueError("Invalid routing Profile page size.")
        if after_profile_id is not None:
            validate_preset_id(after_profile_id)
        result, after = ([], after_profile_id)
        with authority_snapshot(self._connection, self._transactions):
            while len(result) < limit:
                candidates = native_rows(
                    self._connection,
                    "SELECT profile_id FROM (SELECT profile_id FROM routing_profiles UNION SELECT "
                    + _PROFILE_KEY
                    + " AS profile_id FROM events WHERE source=:source) WHERE profile_id IS NULL OR :after_id IS NULL"
                    " OR profile_id>:after_id ORDER BY profile_id NULLS FIRST FETCH FIRST 101 ROWS ONLY",
                    {"source": ROUTING_PROFILE_EVENT_SOURCE, "after_id": after},
                )
                if not candidates:
                    break
                for record in candidates:
                    after = validate_preset_id(record["profile_id"])
                    value = self.get(after)
                    if value is None:
                        raise ValueError("Routing Profile canonical inventory is invalid.")
                    if include_deleted or value.status.value == "active":
                        result.append(value)
                        if len(result) == limit:
                            break
        return tuple(result)

    def record_at_event(self, event_id):
        with authority_snapshot(self._connection, self._transactions):
            row = native_row(
                self._connection,
                "SELECT sequence,event_type,payload_json FROM events WHERE id=:1 AND source=:2",
                (event_id, ROUTING_PROFILE_EVENT_SOURCE),
            )
            if row is None:
                raise ValueError("Routing Profile command receipt is unavailable.")
            payload = decode(row["payload_json"])
            record = self._canonical(payload["profile_id"], row["sequence"])
            if record is None or record != RoutingProfileRecord.from_payload(payload["record"]):
                raise ValueError("Routing Profile historical receipt is invalid.")
            return record

    def event_for_revision(self, profile_id, revision):
        validate_preset_id(profile_id)
        validate_preset_revision(revision)
        with authority_snapshot(self._connection, self._transactions):
            record = native_row(
                self._connection,
                "SELECT id,sequence FROM events WHERE source=:source AND "
                + identity_match("profile_id")
                + " AND "
                + identity_match("record.revision", "revision")
                + " ORDER BY sequence DESC FETCH FIRST 1 ROW ONLY",
                {
                    "source": ROUTING_PROFILE_EVENT_SOURCE,
                    "profile_id": profile_id,
                    "revision": revision,
                },
            )
            if record is None or self.record_at_event(record["id"]).revision != revision:
                raise ValueError("Routing Profile receipt is unavailable.")
            return (record["id"], record["sequence"])
