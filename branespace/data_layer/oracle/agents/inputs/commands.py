"""Captured personal commands, with ordinary conversation fields in native relational rows."""

from branespace.data_layer.common.agent_custody.inputs import (
    execution_fields,
    managed_fields,
    personal_fields,
)
from branespace.data_layer.common.agent_custody.inputs.command_reads import (
    capture_published_command,
    read_command_set,
)
from branespace.data_layer.common.agent_custody.inputs.personal_fields import (
    agent_reference,
    capture_context,
    capture_personal_fields,
    discard_personal_fields,
    insert_context,
    insert_ordinary_fields,
    insert_personal_kind,
    ordinary_fields,
    personal_kind,
    publish_personal,
    read_context,
    read_personal,
    read_personal_fields,
)
from branespace.data_layer.common.transactions import ImplementationBindings
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
    command_implementations_current,
)
from branespace.data_layer.oracle.agents.inputs.execution_commands import (
    ExecutionCommandStore,
    input_statement,
)
from branespace.data_layer.oracle.database.records import insert
from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.oracle.substrate import content as native_content
from branespace.data_layer.oracle.substrate import events as native_events
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    PERSONAL_INPUT_CONTENT_SCHEMA_ID,
)
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectStoreIntegrityError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

from . import content as captured_models
from . import execution_commands, steering


class PersonalCommandContentStore:
    def __init__(self, connection, transactions, *, content, models, require_readable):
        self._connection, self._transactions = connection, transactions
        self._content, self._models, self._require_readable = content, models, require_readable
        self._execution = ExecutionCommandStore(self)
        if models._connection is not connection or models._transactions is not transactions:
            raise TransactionScopeError("Command profile custody belongs to another session.")

    def publish(self, *, brane_id, raw, scope):
        return publish_personal(self, brane_id=brane_id, raw=raw, scope=scope)

    def capture_published(self, *, brane_id, stored, raw, scope, capture=None):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        capture_published_command(
            self, brane_id, stored, raw, scope, _CAPTURE_IMPLEMENTATIONS, capture=capture
        )

    def capture_fields(self, identity, raw, *, scope):
        return self._capture_fields(identity, raw, scope=scope, known_new=False)

    def _capture_fields(self, identity, raw, *, scope, known_new):
        return capture_personal_fields(self, identity, raw, scope=scope, known_new=known_new)

    def read(self, *, brane_id, object_id):
        return read_personal(self, brane_id=brane_id, object_id=object_id)

    def _read_command_batch(self, selectors, *, allow_uncaptured=False, intake_command=None):
        self._require_readable()
        return read_command_set(
            self,
            selectors=selectors,
            allow_uncaptured=allow_uncaptured,
            intake_command=intake_command,
            dialect="oracle",
            classes=(
                PersonalCommandContentStore,
                ExecutionCommandStore,
                native_content.OracleStructuredContentStore,
                captured_models.OracleManagedInputContentStore,
                native_events.OracleEventStore,
            ),
            implementations=_CAPTURE_IMPLEMENTATIONS,
            content_program=native_content._PROMPT_CONTENT_IMPLEMENTATIONS,
            event_program=native_events._EVENT_COMMAND_IMPLEMENTATIONS,
        )

    def read_fields(self, identity):
        return read_personal_fields(self, identity)

    def discard_fields(self, identity, *, scope):
        return discard_personal_fields(self, input_statement, identity, scope=scope)

    def _kind(self, identity):
        return personal_kind(self, input_statement, identity)

    def _insert_kind(self, identity, kind):
        return insert_personal_kind(self, input_statement, identity, kind)

    def _fields(self, identity):
        return ordinary_fields(self, input_statement, identity)

    def _insert_fields(self, values):
        return insert_ordinary_fields(self, input_statement, values)

    def _execute(self, statement, values):
        return execute(self._connection, statement, values)

    def _row(self, statement, values):
        return row(self._connection, statement, values)

    def _rows(self, statement, values):
        return rows(self._connection, statement, values)

    def _insert_text(self, identity, position, text):
        insert(
            self._connection,
            "personal_command_text_blocks",
            {"object_id": identity, "position": position, "block_text": text},
            clob_parameters=("block_text",),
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

    def _agent_reference(self, preset_id, revision):
        return agent_reference(self, input_statement, preset_id, revision)

    def _capture_context(self, command):
        return capture_context(self, input_statement, command)

    def _insert_context(self, identity, command):
        return insert_context(self, input_statement, identity, command)

    def _read_context(self, identity, fields):
        return read_context(self, input_statement, identity, fields)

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


def capture_preserved_domains(store):
    """Only the original fixed personal capture may retain unrelated graphs."""
    commands, content, steer = store._commands, store._content, store._steering
    participants = (
        commands,
        content,
        steer,
        commands._execution,
        commands._models,
        commands._models._events,
    )
    if (
        type(commands) is not PersonalCommandContentStore
        or type(content) is not native_content.OracleStructuredContentStore
        or type(steer) is not steering.OracleSteeringInputContentStore
        or type(commands._execution) is not execution_commands.ExecutionCommandStore
        or type(commands._models) is not captured_models.OracleManagedInputContentStore
        or type(commands._models._events) is not native_events.OracleEventStore
        or not command_implementations_current(_CAPTURE_IMPLEMENTATIONS, participants=participants)
        or not command_implementations_current(
            native_content._PROMPT_CONTENT_IMPLEMENTATIONS, participants=(content,)
        )
    ):
        return ()
    if not command_implementations_current(
        native_events._EVENT_COMMAND_IMPLEMENTATIONS,
        participants=(store._events, commands._models._events),
    ):
        return ()
    return ("catalog", "authorization")


_CAPTURE_IMPLEMENTATIONS = ImplementationBindings(
    binding
    for namespace in (
        globals(),
        vars(captured_models),
        vars(execution_commands),
        vars(steering),
        vars(personal_fields),
        vars(execution_fields),
        vars(managed_fields),
    )
    for binding in capture_command_implementations(namespace)
)


_CLAIM_COMMAND = (
    PersonalCommandContentStore,
    PersonalCommandContentStore.read,
    PersonalCommandContentStore._read_command_batch,
)
