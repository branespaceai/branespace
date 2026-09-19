"""Small event-replayed setup journal. No network, consent or runtime loading."""

from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.client_setup import (
    SETUP_EVENT,
    SETUP_SCHEMA,
    SETUP_SOURCE,
    OAuthClientSetup,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    identity,
)


class SQLiteOAuthClientSetupStore:
    def __init__(self, database, transactions):
        self._db, self._transactions = database, transactions

    def current(self, connection_id):
        row = self._db.execute(
            "SELECT json_extract(payload_json, '$.record.id') AS id FROM events "
            "WHERE event_type = ? AND json_extract(payload_json, '$.record.parents.connection_id') = ? "
            "ORDER BY sequence DESC LIMIT 1",
            (SETUP_EVENT, connection_id),
        ).fetchone()
        return self.get(row["id"]) if row else None

    def get(self, operation_id):
        identity(operation_id)
        previous = None
        first = None
        for row in self._db.execute(
            "SELECT * FROM events WHERE event_type = ? "
            "AND json_extract(payload_json, '$.record.id') = ? ORDER BY sequence",
            (SETUP_EVENT, operation_id),
        ):
            event = event_from_row(row)
            if (
                event.source != SETUP_SOURCE
                or event.actor_id != "local.node.operator"
                or set(event.payload) != {"record", "record_digest"}
            ):
                raise ValueError("client_setup_journal_invalid")
            value = OAuthClientSetup(event.payload["record"])
            if value.digest != event.payload["record_digest"]:
                raise ValueError("client_setup_journal_invalid")
            if previous:
                previous.require_successor(value)
            elif value.payload["revision"] != 1 or value.payload["state"] != "metadata_review":
                raise ValueError("client_setup_journal_invalid")
            previous, first = value, first or event
        if previous:
            brane = SQLiteBraneStore(self._db).get_brane(operation_id)
            if brane is None or (brane.brane_type, brane.source_event_id) != (
                SETUP_SCHEMA,
                first.id,
            ):
                raise ValueError("client_setup_journal_invalid")
            relation = SQLiteRelationStore(self._db).get_relation(operation_id + ":source_id")
            expected = (
                RelationParticipant("setup", RelationTargetType.BRANE, operation_id, 1),
                RelationParticipant(
                    "source_id",
                    RelationTargetType.BRANE,
                    previous.payload["parents"]["source_id"],
                    2,
                ),
            )
            if relation is None or (
                relation.relation_type,
                relation.source_event_id,
                relation.participants,
            ) != (SETUP_SCHEMA + ".source_id", first.id, expected):
                raise ValueError("client_setup_journal_invalid")
        return previous

    def publish(self, scope, expected, value):
        self._transactions.require_active_for_connection(scope, connection=self._db)
        if self.current(value.payload["parents"]["connection_id"]) != expected:
            raise ValueError("client_setup_conflict")
        if expected and value.payload["id"] == expected.payload["id"]:
            expected.require_successor(value)
        elif (
            value.payload["revision"] != 1
            or value.payload["state"] != "metadata_review"
            or expected
            and expected.payload["state"] not in ("ready", "declined", "failed_no_effect")
        ):
            raise ValueError("client_setup_conflict")
        event = SQLiteEventStore(self._db).append(
            event_type=SETUP_EVENT,
            source=SETUP_SOURCE,
            actor_id="local.node.operator",
            payload={"record": value.payload, "record_digest": value.digest},
        )
        if value.payload["revision"] == 1:
            SQLiteBraneStore(self._db).create_brane(
                brane_id=value.payload["id"], brane_type=SETUP_SCHEMA, source_event_id=event.id
            )
            for name in ("source_id",):
                SQLiteRelationStore(self._db).create_relation(
                    relation_id=value.payload["id"] + ":" + name,
                    relation_type=SETUP_SCHEMA + "." + name,
                    participants=(
                        RelationParticipant(
                            "setup", RelationTargetType.BRANE, value.payload["id"], 1
                        ),
                        RelationParticipant(
                            name, RelationTargetType.BRANE, value.payload["parents"][name], 2
                        ),
                    ),
                    source_event_id=event.id,
                )
        return self.get(value.payload["id"])
