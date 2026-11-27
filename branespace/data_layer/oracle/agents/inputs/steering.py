"""Native relational steering content; canonical encoding supplies identity only."""

from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.oracle.database.records import insert
from branespace.data_layer.oracle.database.statements import row
from branespace.kernel.domain.agents.sessions.pending_inputs import PERSONAL_INPUT_CONTENT_SCHEMA_ID
from branespace.kernel.domain.agents.sessions.steering_input_content import SteeringInputCommand
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectStoreIntegrityError


class OracleSteeringInputContentStore:
    def __init__(self, connection, transactions, *, content, require_readable):
        self._connection, self._transactions = connection, transactions
        self._content, self._require_readable = content, require_readable

    def publish(self, *, brane_id, raw, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        command = SteeringInputCommand.from_bytes(raw)
        stored = self._content.publish(
            brane_id=brane_id,
            schema_id=PERSONAL_INPUT_CONTENT_SCHEMA_ID,
            content=raw,
            scope=scope,
        )
        identity = stored.object_id.value
        if (
            self._row(
                "SELECT object_id FROM personal_steering_commands WHERE object_id=:1",
                (identity,),
            )
            is not None
        ):
            if self.read(brane_id=brane_id, object_id=stored.object_id) != command:
                raise ObjectStoreIntegrityError("Captured steering identity conflicts.")
            return stored
        with repository_write(self, scope):
            self._insert(
                (
                    identity,
                    command.text,
                    int(command.surface_present),
                    command.authority_scope,
                    command.shell_origin,
                    command.presenter_session_id,
                )
            )
        return stored

    def read(self, *, brane_id, object_id):
        self._require_readable()
        stored = self._content.inspect_reference(
            brane_id=brane_id,
            schema_id=PERSONAL_INPUT_CONTENT_SCHEMA_ID,
            object_id=object_id,
        )
        if stored.size_bytes > 131_072:
            raise ObjectStoreIntegrityError("Captured steering command exceeds its read bound.")
        fields = self._fields(object_id.value)
        if fields is None or fields["surface_present"] not in (0, 1):
            raise ObjectStoreIntegrityError("Normalized steering command is unavailable.")
        fields["surface_present"] = bool(fields["surface_present"])
        command = SteeringInputCommand(**fields)
        raw = canonical_json_bytes(command.payload())
        if len(raw) != stored.size_bytes or ObjectId.from_bytes(raw) != object_id:
            raise ObjectStoreIntegrityError("Normalized steering differs from captured intent.")
        return command

    def _row(self, statement, values):
        return row(self._connection, statement, values)

    def _insert(self, values):
        insert(
            self._connection,
            "personal_steering_commands",
            dict(
                zip(
                    (
                        "object_id",
                        "command_text",
                        "surface_present",
                        "authority_scope",
                        "shell_origin",
                        "presenter_session_id",
                    ),
                    values,
                    strict=True,
                )
            ),
            clob_parameters=("command_text",),
        )

    def _fields(self, identity):

        with self._connection.cursor() as cursor:
            cursor.execute(
                "SELECT command_text,surface_present,authority_scope,shell_origin,"
                "presenter_session_id FROM personal_steering_commands WHERE object_id=:1",
                (identity,),
                fetch_lobs=True,
            )
            value = cursor.fetchone()
            if value is None:
                return None
            return dict(
                text=value[0].read(1, 16385),
                surface_present=value[1],
                authority_scope=value[2],
                shell_origin=value[3],
                presenter_session_id=value[4],
            )
