"""Captured personal commands, with ordinary conversation fields in native relational rows."""

import json

from branespace.data_layer.common.agent_custody.inputs.command_reads import (
    capture_published_command,
    read_command_set,
)
from branespace.data_layer.common.transactions import ImplementationBindings
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
    command_implementations_current,
)
from branespace.data_layer.common.transactions.phase import repository_write
from branespace.data_layer.oracle.agents.inputs.execution_commands import ExecutionCommandStore
from branespace.data_layer.oracle.database.records import insert
from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.oracle.substrate import content as native_content
from branespace.data_layer.oracle.substrate import events as native_events
from branespace.kernel.domain.agents.inputs.ordinary import OrdinaryCommand, command_kind
from branespace.kernel.domain.agents.inputs.routing import RoutingCommand
from branespace.kernel.domain.agents.inputs.tools import FunctionToolCommand
from branespace.kernel.domain.agents.presets.captured import sequential_profile_snapshot
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    PERSONAL_INPUT_CONTENT_SCHEMA_ID,
    PendingInputConflict,
)
from branespace.kernel.domain.agents.sessions.session_run_limits import (
    SequentialConversationRunLimits,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnAttachment
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectStoreIntegrityError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

from . import content as captured_models
from . import execution_commands, steering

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
        self._execution = ExecutionCommandStore(self)
        if models._connection is not connection or models._transactions is not transactions:
            raise TransactionScopeError("Command profile custody belongs to another session.")

    def publish(self, *, brane_id, raw, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        stored = self._content.publish(
            brane_id=brane_id,
            schema_id=PERSONAL_INPUT_CONTENT_SCHEMA_ID,
            content=raw,
            scope=scope,
        )
        self.capture_published(brane_id=brane_id, stored=stored, raw=raw, scope=scope)
        return stored

    def capture_published(self, *, brane_id, stored, raw, scope, capture=None):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        capture_published_command(
            self, brane_id, stored, raw, scope, _CAPTURE_IMPLEMENTATIONS, capture=capture
        )

    def capture_fields(self, identity, raw, *, scope):
        return self._capture_fields(identity, raw, scope=scope, known_new=False)

    def _capture_fields(self, identity, raw, *, scope, known_new):
        """Project the command inside its owning immutable content envelope."""
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        identity = str.__str__(ObjectId(identity).value)
        value = json.loads(raw)
        kind = command_kind(value)
        command = OrdinaryCommand.from_bytes(raw) if kind in {"ordinary_text", "ordinary"} else None
        controlled = (
            FunctionToolCommand.from_bytes(raw)
            if kind == "function_tools"
            else RoutingCommand.from_bytes(raw)
            if kind == "routing"
            else None
        )
        if canonical_json_bytes(value) != raw:
            raise PendingInputConflict("Captured execution command is not canonical.")
        with repository_write(self, scope):
            if command is not None:
                self._models.capture_profile(
                    command.preset_id, command.preset_revision, historical=True
                )
            if command is not None:
                self._capture_context(command)
            choices = None if controlled is None else self._execution.capture(kind, controlled)
            if not known_new and self._kind(identity) is not None:
                if self.read_fields(identity) != value:
                    raise ObjectStoreIntegrityError("Captured command identity conflicts.")
                return
            self._insert_kind(identity, kind)
            if controlled is not None:
                self._execution.insert(identity, kind, controlled, choices)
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
                        command.sequential_preset_revision,
                        int(command.attachment_egress_confirmed),
                    )
                )
                self._insert_context(identity, command)
                for position, text in enumerate(command.text_blocks, 1):
                    self._insert_text(identity, position, text)

    def read(self, *, brane_id, object_id):
        self._require_readable()
        selected = self._read_command_batch(((brane_id, object_id),))
        if selected is not NotImplemented:
            return selected[0]
        stored = self._content.inspect_reference(
            brane_id=brane_id,
            schema_id=PERSONAL_INPUT_CONTENT_SCHEMA_ID,
            object_id=object_id,
        )
        bound = (
            131_072 if self._kind(object_id.value) in {"ordinary", "ordinary_text"} else 2_000_000
        )
        if stored.size_bytes > bound:
            raise ObjectStoreIntegrityError("Captured command exceeds its read bound.")
        value = self.read_fields(object_id.value)
        raw = canonical_json_bytes(value)
        if len(raw) != stored.size_bytes or ObjectId.from_bytes(raw) != object_id:
            raise ObjectStoreIntegrityError("Execution fields differ from captured intent.")
        return value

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
        """Reconstruct native fields; the owner verifies its complete envelope."""
        self._require_readable()
        ObjectId(identity)
        kind = self._kind(identity)
        if kind is None:
            raise ObjectStoreIntegrityError("Captured command kind is unavailable.")
        if kind in {"function_tools", "routing"}:
            return self._execution.read(identity, kind).payload()
        if kind not in {"ordinary", "ordinary_text"}:
            raise ObjectStoreIntegrityError("Captured command kind is invalid.")
        fields = self._fields(identity)
        if fields is None or any(fields[name] not in (0, 1) for name in _FLAGS):
            raise ObjectStoreIntegrityError("Ordinary command fields are unavailable.")
        for name in _FLAGS:
            fields[name] = bool(fields[name])
        fields["preset_revision"] = fields.pop("profile_revision")
        if self._models.profile_reference(fields["preset_id"], fields["preset_revision"]) is None:
            raise ObjectStoreIntegrityError("Captured profile reference is unavailable.")
        texts = self._texts(identity)
        if tuple(item["position"] for item in texts) != tuple(range(1, len(texts) + 1)):
            raise ObjectStoreIntegrityError("Captured text order is invalid.")
        self._read_context(identity, fields)
        command = OrdinaryCommand(text_blocks=tuple(item["block_text"] for item in texts), **fields)
        value = command.payload()
        if command_kind(value) != kind:
            raise ObjectStoreIntegrityError("Captured command kind differs from its fields.")
        return value

    def discard_fields(self, identity, *, scope):
        """Remove a projection only inside its owner's explicit rebuild writer."""
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        ObjectId(identity)
        self._execute("DELETE FROM personal_command_kinds WHERE object_id=:1", (identity,))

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
            "c.presenter_session_id,c.sequential_revision,c.attachment_egress_confirmed,"
            "a.preset_id AS sequential_preset_id FROM personal_ordinary_commands c JOIN "
            "captured_model_profile_revisions p ON p.revision=c.profile_revision LEFT JOIN "
            "captured_sequential_profile_revisions a ON a.revision=c.sequential_revision WHERE "
            "c.object_id=:1",
            (identity,),
        )

    def _insert_fields(self, values):
        self._execute(
            "INSERT INTO personal_ordinary_commands(object_id,profile_revision,model_id,"
            "model_id_present,attachments_present,attachment_egress_confirmed_present,"
            "sequential_preset_id_present,sequential_preset_revision_present,"
            "run_defaults_present,surface_present,authority_scope,shell_origin,"
            "presenter_session_id,sequential_revision,attachment_egress_confirmed) VALUES (:1,:2,:3,:4,:5,"
            ":6,:7,:8,:9,:10,:11,:12,:13,:14,:15)",
            values,
        )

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
        found = self._row(
            "SELECT * FROM captured_sequential_profile_revisions WHERE revision=:1", (revision,)
        )
        if found is None:
            return None
        event = self._models._events.get_event(found["source_event_id"])
        try:
            profile = sequential_profile_snapshot(event)
        except ValueError, KeyError, TypeError:
            raise ObjectStoreIntegrityError("Captured Agent profile fact is invalid.") from None
        expected = dict(
            preset_id=profile.preset_id, revision=profile.revision, source_event_id=event.id
        )
        if found != expected or profile.preset_id != preset_id or profile.revision != revision:
            raise ObjectStoreIntegrityError("Captured Agent profile identity conflicts.")
        return profile

    def _capture_context(self, command):
        if command.sequential_preset_id is not None:
            preset_id, revision = command.sequential_preset_id, command.sequential_preset_revision
            if self._agent_reference(preset_id, revision) is None:
                event = self._models._profile_event(
                    preset_id, revision, source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE
                )
                profile = sequential_profile_snapshot(event)
                if profile.preset_id != preset_id or profile.revision != revision:
                    raise ObjectStoreIntegrityError("Exact Agent profile is unavailable.")
                self._execute(
                    "INSERT INTO captured_sequential_profile_revisions(revision,preset_id,"
                    "source_event_id) VALUES "
                    "(:1,:2,:3)",
                    (revision, preset_id, event.id),
                )
        for item in command.attachments:
            self._models._attachment(item)

    def _insert_context(self, identity, command):
        for item in command.attachments:
            self._execute(
                "INSERT INTO personal_command_attachments(object_id,position,artifact_version_id,"
                "display_name,"
                "media_type) VALUES (:1,:2,:3,:4,:5)",
                (
                    identity,
                    item.position,
                    item.artifact_version_id,
                    item.display_name,
                    item.media_type,
                ),
            )
        limits = command.run_defaults
        if limits is not None:
            self._execute(
                "INSERT INTO personal_command_run_defaults(object_id,computer_allowance,"
                "delegation_lifetime_seconds,response_operators_present) VALUES (:1,:2,:3,:4)",
                (
                    identity,
                    limits.computer_allowance,
                    limits.delegation_lifetime_seconds,
                    int(limits.response_operators is not None),
                ),
            )
            for position, provider in enumerate(limits.response_operators or (), 1):
                self._execute(
                    "INSERT INTO personal_command_response_operators(object_id,position,provider_id) "
                    "VALUES (:1,:2,:3)",
                    (identity, position, provider),
                )

    def _read_context(self, identity, fields):
        revision = fields.pop("sequential_revision")
        fields["sequential_preset_revision"] = revision
        if (
            revision is not None
            and self._agent_reference(fields["sequential_preset_id"], revision) is None
        ):
            raise ObjectStoreIntegrityError("Captured Agent reference is unavailable.")
        if fields["attachment_egress_confirmed"] not in (0, 1):
            raise ObjectStoreIntegrityError("Captured attachment intent is invalid.")
        fields["attachment_egress_confirmed"] = bool(fields["attachment_egress_confirmed"])
        attachments = self._rows(
            "SELECT a.position,v.artifact_id,a.artifact_version_id,v.content_object_id,a.display_name,"
            "a.media_type,o.size_bytes FROM personal_command_attachments a JOIN "
            "captured_artifact_versions v ON v.artifact_version_id=a.artifact_version_id JOIN "
            "captured_file_objects o ON o.object_id=v.content_object_id WHERE a.object_id=:1 ORDER BY "
            "a.position",
            (identity,),
        )
        fields["attachments"] = tuple(AgentSessionTurnAttachment(**item) for item in attachments)
        limits = self._row(
            "SELECT computer_allowance,delegation_lifetime_seconds,response_operators_present FROM "
            "personal_command_run_defaults WHERE object_id=:1",
            (identity,),
        )
        fields["run_defaults"] = None
        if limits is not None:
            present = limits.pop("response_operators_present")
            operators = self._rows(
                "SELECT position,provider_id FROM personal_command_response_operators WHERE object_id=:1 "
                "ORDER BY position",
                (identity,),
            )
            if (
                present not in (0, 1)
                or (not present and operators)
                or tuple(item["position"] for item in operators)
                != tuple(range(1, len(operators) + 1))
            ):
                raise ObjectStoreIntegrityError("Captured response operator order is invalid.")
            fields["run_defaults"] = SequentialConversationRunLimits(
                **limits,
                response_operators=[item["provider_id"] for item in operators] if present else None,
            )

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
    )
    for binding in capture_command_implementations(namespace)
)


_CLAIM_COMMAND = (
    PersonalCommandContentStore,
    PersonalCommandContentStore.read,
    PersonalCommandContentStore._read_command_batch,
)
