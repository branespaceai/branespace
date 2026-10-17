"""Captured personal commands, with ordinary text fields in native relational rows."""

import json

from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.kernel.domain.agents.inputs.ordinary import OrdinaryTextCommand, command_kind
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    PERSONAL_INPUT_CONTENT_SCHEMA_ID,
    PendingInputConflict,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectStoreIntegrityError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

_FLAGS = (
    "model_id_present",
    "attachments_present",
    "attachment_egress_confirmed_present",
    "sequential_preset_id_present",
    "sequential_preset_revision_present",
    "run_defaults_present",
    "surface_present",
)


class PersonalCommandContentStore:
    def __init__(self, connection, transactions, *, content, models, require_readable):
        self._connection, self._transactions = connection, transactions
        self._content, self._models, self._require_readable = content, models, require_readable
        if models._connection is not connection or models._transactions is not transactions:
            raise TransactionScopeError("Command profile custody belongs to another session.")

    def publish(self, *, brane_id, raw, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        value = json.loads(raw)
        kind = command_kind(value)
        command = OrdinaryTextCommand.from_bytes(raw) if kind == "ordinary_text" else None
        if canonical_json_bytes(value) != raw:
            raise PendingInputConflict("Captured execution command is not canonical.")
        if command is not None:
            self._models.capture_profile(
                command.preset_id, command.preset_revision, historical=True
            )
        stored = self._content.publish(
            brane_id=brane_id,
            schema_id=PERSONAL_INPUT_CONTENT_SCHEMA_ID,
            content=raw,
            scope=scope,
        )
        identity = stored.object_id.value
        if self._kind(identity) is not None:
            if self.read(brane_id=brane_id, object_id=stored.object_id) != value:
                raise ObjectStoreIntegrityError("Captured command identity conflicts.")
            return stored
        self._insert_kind(identity, kind)
        if command is not None:
            self._insert_fields(
                (
                    identity,
                    command.preset_revision,
                    command.model_id,
                    *(int(getattr(command, name)) for name in _FLAGS),
                    command.authority_scope,
                    command.shell_origin,
                    command.presenter_session_id,
                )
            )
            for position, text in enumerate(command.text_blocks, 1):
                self._insert_text(identity, position, text)
        return stored

    def read(self, *, brane_id, object_id):
        self._require_readable()
        stored = self._content.inspect_reference(
            brane_id=brane_id,
            schema_id=PERSONAL_INPUT_CONTENT_SCHEMA_ID,
            object_id=object_id,
        )
        kind = self._kind(object_id.value)
        if kind is None:
            raise ObjectStoreIntegrityError("Captured command kind is unavailable.")
        if kind != "ordinary_text":
            # These execution families remain explicit unfinished normalization;
            # there is no JSON fallback for an ordinary text command.
            raw = self._content.read(
                brane_id=brane_id,
                schema_id=PERSONAL_INPUT_CONTENT_SCHEMA_ID,
                object_id=object_id,
                max_bytes=2_000_000,
            )
            if raw is None:
                raise ObjectStoreIntegrityError("Captured command exceeds its read bound.")
            value = json.loads(raw)
            if command_kind(value) != kind:
                raise ObjectStoreIntegrityError("Captured command kind differs from its body.")
            return value
        if stored.size_bytes > 131_072:
            raise ObjectStoreIntegrityError("Ordinary command exceeds its read bound.")
        fields = self._fields(object_id.value)
        if fields is None or any(fields[name] not in (0, 1) for name in _FLAGS):
            raise ObjectStoreIntegrityError("Ordinary command fields are unavailable.")
        for name in _FLAGS:
            fields[name] = bool(fields[name])
        fields["preset_revision"] = fields.pop("profile_revision")
        if self._models.profile_reference(fields["preset_id"], fields["preset_revision"]) is None:
            raise ObjectStoreIntegrityError("Captured profile reference is unavailable.")
        texts = self._texts(object_id.value)
        if tuple(item["position"] for item in texts) != tuple(range(1, len(texts) + 1)):
            raise ObjectStoreIntegrityError("Captured text order is invalid.")
        command = OrdinaryTextCommand(
            text_blocks=tuple(item["block_text"] for item in texts), **fields
        )
        value = command.payload()
        raw = canonical_json_bytes(value)
        if len(raw) != stored.size_bytes or ObjectId.from_bytes(raw) != object_id:
            raise ObjectStoreIntegrityError("Ordinary fields differ from captured intent.")
        return value

    def _kind(self, identity):
        found = self._row(
            "SELECT command_kind FROM personal_command_kinds WHERE object_id=:1", (identity,)
        )
        return None if found is None else found["command_kind"]

    def _insert_kind(self, identity, kind):
        self._execute(
            "INSERT INTO personal_command_kinds(object_id,command_kind) VALUES (:1,:2)",
            (identity, kind),
        )

    def _fields(self, identity):
        return self._row(
            "SELECT p.preset_id,c.profile_revision,c.model_id,c.model_id_present,"
            "c.attachments_present,c.attachment_egress_confirmed_present,"
            "c.sequential_preset_id_present,c.sequential_preset_revision_present,"
            "c.run_defaults_present,c.surface_present,c.authority_scope,c.shell_origin,"
            "c.presenter_session_id FROM personal_text_commands c JOIN "
            "captured_model_profile_revisions p ON p.revision=c.profile_revision WHERE "
            "c.object_id=:1",
            (identity,),
        )

    def _insert_fields(self, values):
        self._execute(
            "INSERT INTO personal_text_commands(object_id,profile_revision,model_id,"
            "model_id_present,attachments_present,attachment_egress_confirmed_present,"
            "sequential_preset_id_present,sequential_preset_revision_present,"
            "run_defaults_present,surface_present,authority_scope,shell_origin,"
            "presenter_session_id) VALUES (:1,:2,:3,:4,:5,:6,:7,:8,:9,:10,:11,:12,:13)",
            values,
        )

    def _execute(self, statement, values):
        return execute(self._connection, statement, values)

    def _row(self, statement, values):
        return row(self._connection, statement, values)

    def _rows(self, statement, values):
        return rows(self._connection, statement, values)

    def _insert_text(self, identity, position, text):
        execute(
            self._connection,
            "INSERT INTO personal_command_text_blocks(object_id,position,block_text) VALUES (:1,:2,:3)",
            (identity, position, text),
            clob_parameters=("3",),
        )

    def _texts(self, identity):
        with self._connection.cursor() as cursor:
            cursor.execute(
                "SELECT position,block_text FROM personal_command_text_blocks WHERE "
                "object_id=:1 ORDER BY position",
                (identity,),
                fetch_lobs=True,
            )
            return tuple({"position": p, "block_text": text.read(1, 16384)} for p, text in cursor)

    def rebuild(self, *, brane_id, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        cursor = "!"
        while True:
            references = self._rows(
                "SELECT object_id FROM structured_content_references WHERE brane_id=:1 AND "
                "schema_id=:2 AND object_id>:3 ORDER BY object_id FETCH FIRST 100 ROWS ONLY",
                (brane_id, PERSONAL_INPUT_CONTENT_SCHEMA_ID, cursor),
            )
            if not references:
                return
            for reference in references:
                cursor = reference["object_id"]
                raw = self._content.read(
                    brane_id=brane_id,
                    schema_id=PERSONAL_INPUT_CONTENT_SCHEMA_ID,
                    object_id=ObjectId(cursor),
                    max_bytes=2_000_000,
                )
                if raw is None:
                    raise ObjectStoreIntegrityError("Captured command exceeds its rebuild bound.")
                self._execute("DELETE FROM personal_command_kinds WHERE object_id=:1", (cursor,))
                self.publish(brane_id=brane_id, raw=raw, scope=scope)
