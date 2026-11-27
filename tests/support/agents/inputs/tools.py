"""Function-tool command storage retains exact historical selections and opaque arguments."""

from dataclasses import fields, replace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetStatus,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    SequentialAgentRunCompositionPresetRecord,
    SequentialAgentRunFunctionToolPresetDocument,
    sequential_preset_snapshot_payload,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInput
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectStoreIntegrityError
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from tests.contract.tools.agent.test_binding_authority import typed_binding_payload


class ToolCommandContract:
    def test_command_set_matches_scalar_for_complete_tool_and_router_intent(self):
        from branespace.data_layer.common.agent_custody.inputs.command_rowsets import (
            acquire_command_rows,
        )
        from tests.support.agents.performance.timer import StageTimer

        for arrange in (self.tool_queue_fixture, self.router_queue_fixture):
            queue, conversation, command, _ = arrange()
            saved = self.capture_contextual(queue, conversation, command)
            meter = StageTimer()
            meter.watch(acquire_command_rows, kind="count", label="captured_command_set")
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                store = session.personal_inputs._commands
                arguments = dict(
                    brane_id=saved.input_id, object_id=ObjectId(saved.command_object_id)
                )
                with meter:
                    actual = store.read(**arguments)
                self.assertEqual(actual, command)
                self.assertEqual(
                    sum(
                        row["calls"]
                        for row in meter.snapshot()["calls"]
                        if row["boundary"] == "captured_command_set"
                    ),
                    1,
                )
                # An explicitly supplied reader keeps its old scalar program.
                with patch.object(store, "_kind", wraps=store._kind) as supplied:
                    self.assertEqual(store.read(**arguments), actual)
                self.assertGreaterEqual(supplied.call_count, 2)
            with queue.transaction() as store:
                store.advance(saved, state="removed")

    def test_command_set_rejects_missing_controls_children_and_profile_witness(self):
        for arrange in (self.tool_queue_fixture, self.router_queue_fixture):
            queue, conversation, command, profile = arrange()
            saved = self.capture_contextual(queue, conversation, command)
            for table in (
                "personal_execution_controls",
                "personal_command_text_blocks",
                "personal_command_attachments",
                "personal_execution_read_requests",
                "personal_execution_read_arguments",
                "personal_execution_read_bindings",
                "personal_execution_response_operators",
            ):
                with (
                    self.subTest(family=command["family"], table=table),
                    self.assertRaises((ValueError, ObjectStoreIntegrityError)),
                    self.provider.session() as session,
                    session.transaction(),
                ):
                    self.native_delete(session, table, "object_id", saved.command_object_id)
                    session.personal_inputs._commands.read(
                        brane_id=saved.input_id, object_id=ObjectId(saved.command_object_id)
                    )
            table = (
                "captured_routing_profile_revisions"
                if command["family"] == "routing"
                else "captured_sequential_profile_revisions"
            )
            with (
                self.assertRaises(ObjectStoreIntegrityError),
                self.provider.session() as session,
                session.transaction(),
            ):
                self.native_update(
                    session,
                    table,
                    "source_event_id",
                    session.events.list_events()[-1].id,
                    "revision",
                    profile.revision,
                )
                session.personal_inputs._commands.read(
                    brane_id=saved.input_id, object_id=ObjectId(saved.command_object_id)
                )
            with queue.transaction() as store:
                store.advance(saved, state="removed")

    def tool_queue_fixture(self):
        queue, conversation, ordinary, agent = self.contextual_queue_fixture()
        binding = SavedToolBinding(typed_binding_payload())
        document = SequentialAgentRunFunctionToolPresetDocument(
            **{field.name: getattr(agent.document, field.name) for field in fields(agent.document)},
            function_tool_bindings=SavedToolBindingSet((binding,)),
            execution_profile=CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
        )
        profile = SequentialAgentRunCompositionPresetRecord(
            "preset_" + uuid4().hex,
            document,
            "rev_" + uuid4().hex,
            AgentRunCompositionPresetStatus.ACTIVE,
            agent.created_at,
            agent.created_at,
        )
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
                source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                actor_id=None,
                payload=sequential_preset_snapshot_payload(profile, command_origin="local.cli"),
            )
            session.agent_profile_presets.create(
                preset_id=profile.preset_id,
                document=profile.document,
                revision=profile.revision,
                timestamp=profile.created_at,
            )
        command = dict(
            family="function_tools",
            submission=dict(
                preset_id=profile.preset_id,
                expected_revision=profile.revision,
                goal=ordinary["submission"]["goal"],
                attachments=ordinary["submission"]["attachments"],
                attachment_egress_confirmed=True,
                computer_allowance=7,
                delegation_lifetime_seconds=600,
                read_requests=[
                    dict(
                        binding_id=binding.payload["binding_id"],
                        maximum_call_count=2,
                        arguments=[
                            {
                                "document_id": "document:first",
                                "options": {"depth": 2, "include": ["a", None]},
                            },
                            {"document_id": "document:second", "unicode": "Ostrava 🌦️"},
                        ],
                    )
                ],
                response_construction=dict(
                    schema_id="agent.run.sequential.response_construction_selection.v1",
                    schema_version=1,
                    operator_provider_ids=["test.second", "test.first"],
                ),
            ),
        )
        return queue, conversation, command, profile

    def test_tool_command_reopens_without_serialized_command_reads(self):
        queue, conversation, command, _ = self.tool_queue_fixture()
        for changes in ({}, {"read_requests": [], "response_construction": None}):
            candidate = dict(command, submission=command["submission"] | changes)
            saved = self.capture_contextual(queue, conversation, candidate)
            self.assertEqual(self.read_ordinary(queue, saved), candidate)
            with queue.transaction() as store:
                store.advance(saved, state="removed")
        omitted = dict(
            command,
            submission={
                key: value
                for key, value in command["submission"].items()
                if key
                not in {
                    "read_requests",
                    "response_construction",
                    "attachments",
                    "attachment_egress_confirmed",
                }
            },
        )
        saved = self.capture_contextual(queue, conversation, omitted)
        self.assertEqual(self.read_ordinary(queue, saved), omitted)

    def test_tool_command_large_opaque_arguments_and_explicit_empty_selection(self):
        queue, conversation, command, _ = self.tool_queue_fixture()
        command["submission"]["read_requests"][0]["arguments"] = [{"opaque": "🧠" * 20000}]
        command["submission"]["goal"] = [dict(type="text", text="x" + "🧠" * 4095)]
        command["submission"]["response_construction"]["operator_provider_ids"] = []
        command["surface"] = {
            "authority_scope": "test:tools",
            "presenter_session_id": str(uuid4()),
            "shell_origin": "http://127.0.0.1:5173",
        }
        saved = self.capture_contextual(queue, conversation, command)
        self.assertEqual(self.read_ordinary(queue, saved), command)
        self.assertFalse((self.home / "objects").exists())

    def test_tool_command_historical_binding_survives_profile_edit(self):
        queue, conversation, command, profile = self.tool_queue_fixture()
        old_binding = profile.document.function_tool_bindings.bindings[0]
        new_binding = SavedToolBinding(
            dict(old_binding.payload) | {"tool_options_snapshot_id": str(uuid4())}
        )
        updated = replace(
            profile,
            revision="rev_" + uuid4().hex,
            updated_at="2026-10-16T12:01:00.000Z",
            document=replace(
                profile.document, function_tool_bindings=SavedToolBindingSet((new_binding,))
            ),
        )
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
                source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                actor_id=None,
                payload=sequential_preset_snapshot_payload(updated, command_origin="local.cli"),
            )
            session.agent_profile_presets.replace(
                preset_id=updated.preset_id,
                document=updated.document,
                revision=updated.revision,
                timestamp=updated.updated_at,
            )
        original = self.capture_contextual(queue, conversation, command)
        self.assertEqual(self.read_ordinary(queue, original), command)
        with queue.transaction() as store:
            store.advance(original, state="removed")
        newer = dict(
            command, submission=command["submission"] | {"expected_revision": updated.revision}
        )
        saved = self.capture_contextual(queue, conversation, newer)
        self.assertEqual(self.read_ordinary(queue, saved), newer)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.personal_inputs._commands.read(
                    brane_id=original.input_id, object_id=ObjectId(original.command_object_id)
                ),
                command,
            )
        # Repointing an old request to the new binding (same binding ID) is not valid.
        with (
            self.provider.session() as session,
            self.assertRaises(ObjectStoreIntegrityError),
            session.transaction(),
        ):
            self.native_update(
                session,
                "personal_execution_read_bindings",
                "binding_digest",
                new_binding.digest,
                "object_id",
                original.command_object_id,
            )
            session.personal_inputs._commands.read(
                brane_id=original.input_id, object_id=ObjectId(original.command_object_id)
            )

    def test_tool_command_native_constraints_and_binding_witness(self):
        queue, conversation, command, profile = self.tool_queue_fixture()
        saved = self.capture_contextual(queue, conversation, command)
        for table, column, value in (
            ("personal_tool_commands", "profile_revision", "rev_" + "f" * 32),
            ("personal_execution_read_bindings", "binding_digest", "sha256:" + "f" * 64),
            ("personal_execution_read_arguments", "request_position", 2),
        ):
            with (
                self.subTest(column=column),
                self.provider.session() as session,
                self.assertRaises(self.constraint_error),
                session.transaction(),
            ):
                self.native_update(
                    session, table, column, value, "object_id", saved.command_object_id
                )
        for table, column, value in (
            ("personal_execution_controls", "computer_allowance", 0),
            ("personal_execution_controls", "delegation_lifetime_seconds", 9007199254740992),
            ("personal_execution_controls", "attachments_present", 0),
            ("personal_execution_controls", "response_construction_present", 0),
            ("personal_execution_read_requests", "maximum_call_count", 33),
            ("personal_execution_read_arguments", "position", 0),
            ("personal_execution_read_arguments", "arguments_json", "[]"),
            ("personal_execution_response_operators", "position", 33),
        ):
            with (
                self.subTest(column=column),
                self.provider.session() as session,
                self.assertRaises(getattr(self, "check_constraint_error", self.constraint_error)),
                session.transaction(),
            ):
                self.native_update(
                    session, table, column, value, "object_id", saved.command_object_id
                )
        with (
            self.provider.session() as session,
            self.assertRaises(getattr(self, "check_constraint_error", self.constraint_error)),
            session.transaction(),
        ):
            session.personal_inputs._commands._execution._insert_argument(
                saved.command_object_id,
                1,
                3,
                canonical_json_bytes({"opaque": "🧠" * 32768}).decode(),
            )
        binding = profile.document.function_tool_bindings.bindings[0]
        with (
            self.provider.session() as session,
            self.assertRaises(ObjectStoreIntegrityError),
            session.transaction(),
        ):
            self.native_update(
                session,
                "captured_tool_binding_references",
                "source_event_id",
                session.events.list_events()[-1].id,
                "binding_digest",
                binding.digest,
            )
            session.personal_inputs._commands.read(
                brane_id=saved.input_id, object_id=ObjectId(saved.command_object_id)
            )
        self.assertEqual(self.read_ordinary(queue, saved), command)

    def test_tool_command_missing_children_rebuild_every_retained_revision(self):
        queue, conversation, command, _ = self.tool_queue_fixture()
        first = self.capture_contextual(queue, conversation, command)
        edited = queue.edit(
            session_id=conversation.conversation_id,
            input_id=first.input_id,
            revision=first.revision,
            action="edit",
            text="Changed tool goal",
        )
        expected = dict(
            command,
            submission=command["submission"]
            | {"goal": [dict(type="text", text="Changed tool goal")]},
        )
        for table in (
            "personal_execution_read_arguments",
            "personal_execution_read_requests",
            "personal_execution_response_operators",
            "personal_command_attachments",
        ):
            with self.provider.session() as session, session.transaction():
                self.native_delete(session, table, "object_id", edited.command_object_id)
            with self.assertRaises((ObjectStoreIntegrityError, ValueError)):
                self.read_ordinary(queue, edited)
            with queue.transaction() as store:
                store.rebuild_commands(first.input_id)
            self.assertEqual(self.read_ordinary(queue, edited), expected)
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(
                    session.personal_inputs._commands.read(
                        brane_id=first.input_id, object_id=ObjectId(first.command_object_id)
                    ),
                    command,
                )
        with self.provider.session() as session, session.transaction():
            self.native_update(
                session,
                "personal_execution_read_arguments",
                "arguments_json",
                '{"tampered":true}',
                "object_id",
                edited.command_object_id,
            )
        with self.assertRaises(ObjectStoreIntegrityError):
            self.read_ordinary(queue, edited)

    def test_tool_command_failed_or_unknown_binding_capture_leaves_no_partial_rows(self):
        queue, conversation, command, profile = self.tool_queue_fixture()
        raw = canonical_json_bytes(command)
        identity = ObjectId.from_bytes(raw)
        record = PendingInput(
            input_id=str(uuid4()),
            session_id=conversation.conversation_id,
            mode="queue",
            revision=1,
            state="pending",
            position=1,
            command_object_id=identity.value,
            request_digest=identity.value,
        )
        with queue.transaction() as store:
            before = store._events.list_events()
            with (
                patch.object(
                    store._commands._execution,
                    "_insert_argument",
                    side_effect=RuntimeError("argument write failed"),
                ),
                self.assertRaisesRegex(RuntimeError, "argument write failed"),
            ):
                store.put(record, content=raw)
            self.assertIsNone(store.get(record.input_id))
            self.assertEqual(store._events.list_events(), before)
            with self.assertRaises(ObjectStoreIntegrityError):
                store._commands._execution._tool_profile(profile.preset_id, profile.revision)
        self.assertEqual(self.body_count(identity), 0)
        command["submission"]["read_requests"][0]["binding_id"] = str(uuid4())
        with self.assertRaises(ObjectStoreIntegrityError):
            self.capture_contextual(queue, conversation, command)
        self.assertEqual(self.body_count(ObjectId.from_bytes(canonical_json_bytes(command))), 0)

    def test_tool_command_corrupt_argument_fanout_is_bounded(self):
        queue, conversation, command, _ = self.tool_queue_fixture()
        request = dict(command["submission"]["read_requests"][0], arguments=[{}] * 16)
        command["submission"]["read_requests"] = [request, request]
        saved = self.capture_contextual(queue, conversation, command)
        self.assertEqual(self.read_ordinary(queue, saved), command)
        with self.provider.session() as session, session.transaction():
            tools = session.personal_inputs._commands._execution
            tools._insert_argument(saved.command_object_id, 2, 17, "{}")
            tools._insert_argument(saved.command_object_id, 2, 18, "{}")
            self.assertEqual(len(tools._arguments(saved.command_object_id)), 33)
        with self.assertRaisesRegex(ObjectStoreIntegrityError, "aggregate row bound"):
            self.read_ordinary(queue, saved)
