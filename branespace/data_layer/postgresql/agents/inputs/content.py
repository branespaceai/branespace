"""Native normalized managed commands; exact JSON is retained only as an encoding."""

from branespace.data_layer.common.agent_custody.inputs.managed_fields import (
    capture_attachment,
    capture_profile,
    profile_reference,
    publish_managed,
    read_managed,
)
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
)
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError

from .execution_commands import input_statement


class PostgreSQLManagedInputContentStore:
    def __init__(self, connection, transactions, *, content, presets, require_readable):
        self._connection, self._transactions = connection, transactions
        self._content, self._presets = content, presets
        self._require_readable = require_readable
        self._events = PostgreSQLEventStore(connection, transactions)

    def profile_reference(self, preset_id, revision):
        return profile_reference(self, input_statement, preset_id, revision)

    def capture_profile(self, preset_id, revision, *, historical=False):
        return capture_profile(self, input_statement, preset_id, revision, historical=historical)

    def _attachment(self, item):
        return capture_attachment(self, input_statement, item)

    def publish(self, *, brane_id, command, scope):
        return publish_managed(
            self, input_statement, brane_id=brane_id, command=command, scope=scope
        )

    def read(self, *, brane_id, object_id):
        return read_managed(self, input_statement, brane_id=brane_id, object_id=object_id)

    def _execute(self, statement, values):
        return self._connection.execute(statement, values)

    def _row(self, statement, values):
        row = self._connection.execute(statement, values).fetchone()
        return None if row is None else dict(row)

    def _rows(self, statement, values):
        return tuple(dict(row) for row in self._connection.execute(statement, values).fetchall())

    def _insert_text(self, identity, position, text):
        self._execute(
            "INSERT INTO managed_input_text_blocks(object_id,position,block_text) VALUES (%s,%s,%s)",
            (identity, position, text),
        )

    def _texts(self, identity):
        return self._rows(
            "SELECT position,substr(block_text,1,16384) AS block_text "
            "FROM managed_input_text_blocks WHERE object_id=%s ORDER BY position",
            (identity,),
        )

    def _profile_event(
        self, preset_id, revision, *, source=AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE
    ):
        found = self._rows(
            "SELECT id FROM events WHERE source=%s AND (payload_json::jsonb->>'preset_id') "
            'COLLATE "C"=%s AND (payload_json::jsonb->>\'revision\') COLLATE "C"=%s ORDER BY '
            "sequence LIMIT 2",
            (source, preset_id, revision),
        )
        if len(found) != 1:
            raise ObjectStoreIntegrityError("Exact historical profile revision is unavailable.")
        return self._events.get_event(found[0]["id"])
