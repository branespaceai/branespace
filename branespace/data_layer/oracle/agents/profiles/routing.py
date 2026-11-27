"""Native routing Profile receipts and exact canonical pagination."""

from contextlib import closing
from itertools import islice

from branespace.data_layer.common.agent_custody.routing_profiles.current import (
    RoutingCurrentProjection,
)
from branespace.data_layer.oracle.agents.profiles.routing_fields import RoutingProfileFields
from branespace.data_layer.oracle.database.event_queries import identity_match
from branespace.data_layer.oracle.database.snapshots import authority_snapshot, decode
from branespace.data_layer.oracle.database.statements import execute, iter_rows
from branespace.data_layer.oracle.database.statements import row as native_row
from branespace.data_layer.oracle.substrate.events import _event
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


class OracleRoutingProfileStore:
    def __init__(self, connection, transactions: OracleUnitOfWork):
        self._connection = connection
        self._fields = RoutingProfileFields(connection, transactions)
        self._transactions = transactions
        self._current = RoutingCurrentProjection(
            connection,
            self._fields,
            dialect="oracle",
            read=self._read,
            execute=self._execute,
            event=_event,
        )

    def _read(self, statement, parameters, maximum_rows):
        with closing(iter_rows(self._connection, statement, parameters)) as rows:
            values = tuple(islice(rows, maximum_rows + 1))
        if len(values) > maximum_rows:
            raise ValueError("Routing Profile read exceeded its declared bound.")
        return values

    def _execute(self, statement, parameters):
        return execute(self._connection, statement, parameters)

    def get(self, profile_id):
        validate_preset_id(profile_id)
        with authority_snapshot(self._connection, self._transactions):
            if iter_rows is not _ROUTING_ROWS:
                return self._current.get(profile_id)
            return self._current.read_in_session(self, profile_id, native_read=_ROUTING_READ)

    def audit(self, profile_id):
        """Validate full canonical history and its current normalized projection."""
        validate_preset_id(profile_id)
        with authority_snapshot(self._connection, self._transactions):
            projected = self._fields.read(profile_id)
            canonical = self._canonical(profile_id)
            if projected != canonical or self._current.get(profile_id) != canonical:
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
        with (
            authority_snapshot(self._connection, self._transactions),
            self._transactions.savepoint(),
        ):
            self._current.save(record)

    def list_records(self, *, limit, after_profile_id=None, include_deleted=False):
        with authority_snapshot(self._connection, self._transactions):
            return self._current.list_records(
                limit=limit,
                after_profile_id=after_profile_id,
                include_deleted=include_deleted,
            )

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


_ROUTING_READ = OracleRoutingProfileStore._read
_ROUTING_ROWS = iter_rows
