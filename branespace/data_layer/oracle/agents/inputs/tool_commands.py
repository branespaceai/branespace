"""Native relational function-tool commands and immutable binding references."""

from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
    AgentRunSequentialResponseConstructionSelection,
)
from branespace.kernel.domain.agents.inputs.tools import CapturedReadRequest, FunctionToolCommand
from branespace.kernel.domain.agents.presets.captured import sequential_profile_snapshot
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnAttachment
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError

_FLAGS = (
    "attachments_present",
    "attachment_egress_confirmed_present",
    "read_requests_present",
    "response_construction_present",
    "surface_present",
)


class FunctionToolCommandStore:
    def __init__(self, owner):
        self._owner = owner

    def _profile(self, preset_id, revision, *, capture=False):
        owner = self._owner
        found = owner._row(
            "SELECT * FROM captured_sequential_profile_revisions WHERE revision=:1", (revision,)
        )
        if found is None:
            if not capture:
                raise ObjectStoreIntegrityError("Captured function-tool revision is unavailable.")
            event = owner._models._profile_event(
                preset_id, revision, source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE
            )
        else:
            event = owner._models._events.get_event(found["source_event_id"])
        try:
            profile = sequential_profile_snapshot(event, function_tools=True)
        except ValueError, KeyError, TypeError:
            raise ObjectStoreIntegrityError("Captured function-tool snapshot is invalid.") from None
        expected = dict(
            preset_id=profile.preset_id, revision=profile.revision, source_event_id=event.id
        )
        if (
            profile.preset_id != preset_id
            or profile.revision != revision
            or (found is not None and found != expected)
        ):
            raise ObjectStoreIntegrityError("Captured function-tool identity conflicts.")
        if found is None:
            owner._execute(
                "INSERT INTO captured_sequential_profile_revisions(revision,preset_id,"
                "source_event_id) VALUES (:1,:2,:3)",
                (revision, preset_id, event.id),
            )
        return profile, event.id

    def _verify_binding(self, row, binding, witnesses):
        if (
            row is None
            or row["binding_digest"] != binding.digest
            or row["binding_id"] != binding.payload["binding_id"]
        ):
            raise ObjectStoreIntegrityError("Captured read binding is unavailable.")
        event_id = row["source_event_id"]
        if event_id not in witnesses:
            event = self._owner._models._events.get_event(event_id)
            try:
                witnesses[event_id] = sequential_profile_snapshot(event, function_tools=True)
            except ValueError, KeyError, TypeError:
                raise ObjectStoreIntegrityError("Captured binding witness is invalid.") from None
        items = witnesses[event_id].document.function_tool_bindings.bindings
        position = row["binding_position"]
        if (
            type(position) is not int
            or not 1 <= position <= len(items)
            or items[position - 1].digest != binding.digest
        ):
            raise ObjectStoreIntegrityError(
                "Captured binding proof differs from the selected tool."
            )

    def capture(self, command):
        profile, event_id = self._profile(
            command.preset_id, command.expected_revision, capture=True
        )
        bindings = {
            v.payload["binding_id"]: v for v in profile.document.function_tool_bindings.bindings
        }
        witnesses = {event_id: profile}
        captured = set()
        for request in command.read_requests:
            binding = bindings.get(request.binding_id)
            if binding is None:
                raise ObjectStoreIntegrityError(
                    "Read request does not name a tool in the captured Profile."
                )
            if binding.digest in captured:
                continue
            captured.add(binding.digest)
            found = self._owner._row(
                "SELECT * FROM captured_tool_binding_references WHERE binding_digest=:1",
                (binding.digest,),
            )
            if found is None:
                self._owner._execute(
                    "INSERT INTO captured_tool_binding_references(binding_digest,binding_id,"
                    "source_event_id,binding_position) VALUES (:1,:2,:3,:4)",
                    (binding.digest, request.binding_id, event_id, binding.payload["ordinal"]),
                )
            else:
                self._verify_binding(found, binding, witnesses)
        for item in command.attachments:
            self._owner._models._attachment(item)
        return bindings

    def insert(self, identity, command, bindings):
        owner = self._owner
        owner._execute(
            "INSERT INTO personal_tool_commands(object_id,profile_revision,computer_allowance,"
            "delegation_lifetime_seconds,attachments_present,"
            "attachment_egress_confirmed_present,read_requests_present,"
            "response_construction_present,surface_present,attachment_egress_confirmed,"
            "response_selection_present,authority_scope,shell_origin,presenter_session_id) "
            "VALUES (:1,:2,:3,:4,:5,:6,:7,:8,:9,:10,:11,:12,:13,:14)",
            (
                identity,
                command.expected_revision,
                command.computer_allowance,
                command.delegation_lifetime_seconds,
                *(int(getattr(command, name)) for name in _FLAGS),
                int(command.attachment_egress_confirmed),
                int(command.response_construction is not None),
                command.authority_scope,
                command.shell_origin,
                command.presenter_session_id,
            ),
        )
        for position, text in enumerate(command.text_blocks, 1):
            owner._insert_text(identity, position, text)
        for item in command.attachments:
            owner._execute(
                "INSERT INTO personal_command_attachments(object_id,position,artifact_version_id,"
                "display_name,media_type) VALUES (:1,:2,:3,:4,:5)",
                (
                    identity,
                    item.position,
                    item.artifact_version_id,
                    item.display_name,
                    item.media_type,
                ),
            )
        for position, request in enumerate(command.read_requests, 1):
            owner._execute(
                "INSERT INTO personal_tool_read_requests(object_id,position,binding_digest,"
                "maximum_call_count) VALUES (:1,:2,:3,:4)",
                (
                    identity,
                    position,
                    bindings[request.binding_id].digest,
                    request.maximum_call_count,
                ),
            )
            for argument_position, raw in enumerate(request.arguments, 1):
                self._insert_argument(identity, position, argument_position, raw.decode())
        if command.response_construction is not None:
            for position, provider_id in enumerate(
                command.response_construction.operator_provider_ids, 1
            ):
                owner._execute(
                    "INSERT INTO personal_tool_response_operators(object_id,position,provider_id) "
                    "VALUES (:1,:2,:3)",
                    (identity, position, provider_id),
                )

    def read(self, identity):
        owner = self._owner
        fields = owner._row(
            "SELECT p.preset_id,c.profile_revision,c.computer_allowance,"
            "c.delegation_lifetime_seconds,c.attachments_present,"
            "c.attachment_egress_confirmed_present,c.read_requests_present,"
            "c.response_construction_present,c.surface_present,c.attachment_egress_confirmed,"
            "c.response_selection_present,c.authority_scope,c.shell_origin,"
            "c.presenter_session_id FROM personal_tool_commands c JOIN "
            "captured_sequential_profile_revisions p ON p.revision=c.profile_revision WHERE "
            "c.object_id=:1",
            (identity,),
        )
        if fields is None or any(
            fields[name] not in (0, 1)
            for name in (*_FLAGS, "attachment_egress_confirmed", "response_selection_present")
        ):
            raise ObjectStoreIntegrityError("Captured function-tool fields are unavailable.")
        for name in (*_FLAGS, "attachment_egress_confirmed", "response_selection_present"):
            fields[name] = bool(fields[name])
        fields["expected_revision"] = fields.pop("profile_revision")
        profile, event_id = self._profile(fields["preset_id"], fields["expected_revision"])
        bindings = {v.digest: v for v in profile.document.function_tool_bindings.bindings}
        texts = owner._texts(identity)
        self._ordered(texts)
        fields["text_blocks"] = tuple(v["block_text"] for v in texts)
        attachments = owner._rows(
            "SELECT a.position,v.artifact_id,a.artifact_version_id,v.content_object_id,"
            "a.display_name,a.media_type,o.size_bytes FROM personal_command_attachments a JOIN "
            "captured_artifact_versions v ON v.artifact_version_id=a.artifact_version_id JOIN "
            "captured_file_objects o ON o.object_id=v.content_object_id WHERE a.object_id=:1 "
            "ORDER BY a.position",
            (identity,),
        )
        fields["attachments"] = tuple(AgentSessionTurnAttachment(**v) for v in attachments)
        requests = owner._rows(
            "SELECT r.position,r.maximum_call_count,b.binding_digest,b.binding_id,"
            "b.source_event_id,b.binding_position FROM personal_tool_read_requests r JOIN "
            "captured_tool_binding_references b ON b.binding_digest=r.binding_digest WHERE "
            "r.object_id=:1 ORDER BY r.position",
            (identity,),
        )
        self._ordered(requests)
        arguments = self._arguments(identity)
        if len(arguments) > 32:
            raise ObjectStoreIntegrityError("Captured arguments exceed their aggregate row bound.")
        grouped = {v["position"]: [] for v in requests}
        for row in arguments:
            if row["request_position"] not in grouped:
                raise ObjectStoreIntegrityError("Captured argument has no request.")
            grouped[row["request_position"]].append(row)
        values = []
        witnesses = {event_id: profile}
        for row in requests:
            binding = bindings.get(row["binding_digest"])
            if binding is None:
                raise ObjectStoreIntegrityError(
                    "Captured read binding is outside the selected Profile."
                )
            self._verify_binding(row, binding, witnesses)
            args = grouped[row["position"]]
            self._ordered(args)
            values.append(
                CapturedReadRequest(
                    row["binding_id"],
                    row["maximum_call_count"],
                    tuple(v["arguments_json"].encode() for v in args),
                )
            )
        fields["read_requests"] = tuple(values)
        selected = fields.pop("response_selection_present")
        operators = owner._rows(
            "SELECT position,provider_id FROM personal_tool_response_operators WHERE "
            "object_id=:1 ORDER BY position",
            (identity,),
        )
        self._ordered(operators)
        if operators and not selected:
            raise ObjectStoreIntegrityError("Captured response selection is absent.")
        fields["response_construction"] = (
            None
            if not selected
            else AgentRunSequentialResponseConstructionSelection(
                dict(
                    schema_id=AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
                    schema_version=1,
                    operator_provider_ids=[v["provider_id"] for v in operators],
                )
            )
        )
        return FunctionToolCommand(**fields)

    @staticmethod
    def _ordered(rows):
        if tuple(v["position"] for v in rows) != tuple(range(1, len(rows) + 1)):
            raise ObjectStoreIntegrityError("Captured command child order is invalid.")

    def _insert_argument(self, identity, request_position, position, text):
        from branespace.data_layer.oracle.database.statements import execute

        execute(
            self._owner._connection,
            "INSERT INTO personal_tool_read_arguments(object_id,request_position,position,"
            "arguments_json) VALUES (:1,:2,:3,:4)",
            (identity, request_position, position, text),
            clob_parameters=("4",),
        )

    def _arguments(self, identity):
        from oracledb import DB_TYPE_CLOB

        def locator(cursor, metadata):
            # Keep JSON-marked CLOBs bounded; the driver must not decode them eagerly.
            if metadata.type_code == DB_TYPE_CLOB:
                return cursor.var(DB_TYPE_CLOB, arraysize=cursor.arraysize)

        with self._owner._connection.cursor() as cursor:
            cursor.outputtypehandler = locator
            cursor.execute(
                "SELECT request_position,position,arguments_json FROM personal_tool_read_arguments "
                "WHERE object_id=:1 ORDER BY request_position,position FETCH FIRST 33 ROWS ONLY",
                (identity,),
                fetch_lobs=True,
            )
            return tuple(
                dict(request_position=r, position=p, arguments_json=t.read(1, 131072))
                for r, p, t in cursor
            )
