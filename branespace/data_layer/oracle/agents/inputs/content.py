"""Native normalized managed commands; exact JSON is retained only as an encoding."""

from branespace.data_layer.common.agent_custody.inputs.managed_fields import (
    capture_attachment,
    capture_profile,
    profile_reference,
    publish_managed,
    read_managed,
)
from branespace.data_layer.oracle.database.records import insert
from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.oracle.substrate.events import OracleEventStore
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
)
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError

from .execution_commands import input_statement


class OracleManagedInputContentStore:
    def __init__(self, connection, transactions, *, content, presets, require_readable):
        self._connection, self._transactions = connection, transactions
        self._content, self._presets = content, presets
        self._require_readable = require_readable
        self._events = OracleEventStore(connection, transactions)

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
        return execute(self._connection, statement, values)

    def _row(self, statement, values):
        return row(self._connection, statement, values)

    def _rows(self, statement, values):
        return rows(self._connection, statement, values)

    def _insert_text(self, identity, position, text):
        insert(
            self._connection,
            "managed_input_text_blocks",
            {"object_id": identity, "position": position, "block_text": text},
            clob_parameters=("block_text",),
        )

    def _texts(self, identity):
        with self._connection.cursor() as cursor:
            cursor.execute(
                "SELECT position,block_text FROM managed_input_text_blocks WHERE object_id=:1 ORDER BY position",
                (identity,),
                fetch_lobs=True,
            )
            return tuple({"position": p, "block_text": text.read(1, 16384)} for p, text in cursor)

    def _profile_event(
        self, preset_id, revision, *, source=AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE
    ):
        found = self._rows(
            "SELECT id FROM events WHERE source=:1 AND JSON_VALUE(payload_json,'$.preset_id' "
            "RETURNING VARCHAR2(64))=:2 AND JSON_VALUE(payload_json,'$.revision' RETURNING "
            "VARCHAR2(64))=:3 ORDER BY sequence FETCH FIRST 2 ROWS ONLY",
            (source, preset_id, revision),
        )
        if len(found) != 1:
            raise ObjectStoreIntegrityError("Exact historical profile revision is unavailable.")
        return self._events.get_event(found[0]["id"])
