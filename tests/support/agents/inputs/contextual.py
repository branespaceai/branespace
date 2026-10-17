"""Queued Agent intent uses relational selections, limits and artifact references."""

from dataclasses import asdict, replace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetStatus,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    SequentialAgentRunCompositionPresetDocumentV5,
    SequentialAgentRunCompositionPresetRecord,
    sequential_preset_snapshot_payload,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInput
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnAttachment
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.resources.resource_selections import ComputerSelectionId
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectStoreIntegrityError


class ContextualCommandContract:
    def capture_contextual(self, queue, conversation, command):
        # Test the bound storage port. Selected intake admission remains separate.
        raw = canonical_json_bytes(command)
        record = PendingInput(
            input_id=str(uuid4()),
            session_id=conversation.conversation_id,
            mode="queue",
            revision=1,
            state="pending",
            position=1,
            command_object_id=ObjectId.from_bytes(raw).value,
            request_digest=ObjectId.from_bytes(raw).value,
        )
        with queue.transaction() as store:
            return store.put(record, content=raw)

    def contextual_queue_fixture(self):
        queue, conversation, command = self.personal_queue_fixture()
        stamp = "2026-10-16T12:00:00.000Z"
        profile = SequentialAgentRunCompositionPresetRecord(
            "preset_" + uuid4().hex,
            SequentialAgentRunCompositionPresetDocumentV5(
                "Saved Agent",
                "test.agent",
                "test.agent.plugin",
                "test.model",
                "test.model.plugin",
                "test-model",
                "disabled",
                None,
                None,
                None,
                None,
                ComputerSelectionId("sha256:" + "1" * 64),
                None,
                None,
                None,
                None,
                None,
                None,
            ),
            "rev_" + uuid4().hex,
            AgentRunCompositionPresetStatus.ACTIVE,
            stamp,
            stamp,
        )
        with self.provider.session() as session, session.transaction() as scope:
            session.events.append(
                event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
                source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                actor_id=None,
                payload=sequential_preset_snapshot_payload(profile, command_origin="local.cli"),
            )
            session.sequential_presets.create(
                preset_id=profile.preset_id,
                document=profile.document,
                revision=profile.revision,
                timestamp=stamp,
            )
            artifact = self.create_brane(session, scope, "core.artifact")
            version = self.create_brane(session, scope, "core.artifact.version")
        attachment = AgentSessionTurnAttachment(
            1,
            artifact,
            version,
            ObjectId.from_bytes(b"physical bytes").value,
            "Forecast 🌦️.png",
            "image/png",
            len(b"physical bytes"),
        )
        command["submission"].update(
            sequential_preset_id=profile.preset_id,
            sequential_preset_revision=profile.revision,
            attachments=[asdict(attachment)],
            attachment_egress_confirmed=True,
            run_defaults=dict(
                computer_allowance=9007199254740991,
                delegation_lifetime_seconds=600,
                response_operators=["test.response"],
            ),
        )
        return queue, conversation, command, profile

    def test_contextual_command_reads_native_limits_attachments_and_selections(self):
        queue, conversation, command, _ = self.contextual_queue_fixture()
        for operators in (None, [], ["test.second", "test.first"]):
            candidate = dict(
                command,
                submission=command["submission"]
                | {
                    "run_defaults": command["submission"]["run_defaults"]
                    | {"response_operators": operators}
                },
            )
            saved = self.capture_contextual(queue, conversation, candidate)
            self.assertEqual(self.read_ordinary(queue, saved), candidate)
            with queue.transaction() as store:
                store.advance(saved, state="removed")
        # A contextual Basic Inference command has no Agent selection or Run limits.
        plain = dict(
            command,
            submission={
                k: v
                for k, v in command["submission"].items()
                if k not in {"sequential_preset_id", "sequential_preset_revision", "run_defaults"}
            },
        )
        saved = self.capture_contextual(queue, conversation, plain)
        self.assertEqual(self.read_ordinary(queue, saved), plain)
        self.assertFalse((self.home / "objects").exists())

    def test_contextual_command_preserves_historical_agent_revision(self):
        queue, conversation, command, profile = self.contextual_queue_fixture()
        updated = replace(
            profile,
            revision="rev_" + uuid4().hex,
            updated_at="2026-10-16T12:01:00.000Z",
            document=replace(profile.document, model_id="different-model"),
        )
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
                source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                actor_id=None,
                payload=sequential_preset_snapshot_payload(updated, command_origin="local.cli"),
            )
            session.sequential_presets.replace(
                preset_id=updated.preset_id,
                document=updated.document,
                revision=updated.revision,
                timestamp=updated.updated_at,
            )
        saved = self.capture_contextual(queue, conversation, command)
        self.assertEqual(self.read_ordinary(queue, saved), command)

    def test_contextual_command_constraints_and_canonical_agent_reference(self):
        queue, conversation, command, profile = self.contextual_queue_fixture()
        saved = self.capture_contextual(queue, conversation, command)
        for table, column, value in (
            ("personal_ordinary_commands", "sequential_revision", "rev_" + "f" * 32),
            ("personal_command_attachments", "artifact_version_id", str(uuid4())),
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
            ("personal_ordinary_commands", "sequential_preset_id_present", 0),
            ("personal_ordinary_commands", "attachments_present", 0),
            ("personal_command_run_defaults", "computer_allowance", 0),
            ("personal_command_run_defaults", "delegation_lifetime_seconds", 9007199254740992),
            ("personal_command_run_defaults", "response_operators_present", 2),
            ("personal_command_response_operators", "position", 33),
            ("personal_command_attachments", "position", 9),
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
            self.assertRaises(ObjectStoreIntegrityError),
            session.transaction(),
        ):
            self.native_update(
                session,
                "captured_sequential_profile_revisions",
                "source_event_id",
                session.events.list_events()[-1].id,
                "revision",
                profile.revision,
            )
            session.personal_inputs._commands.read(
                brane_id=saved.input_id, object_id=ObjectId(saved.command_object_id)
            )
        self.assertEqual(self.read_ordinary(queue, saved), command)

    def test_contextual_command_missing_or_changed_children_fail_until_rebuilt(self):
        queue, conversation, command, _ = self.contextual_queue_fixture()
        first = self.capture_contextual(queue, conversation, command)
        edited = queue.edit(
            session_id=conversation.conversation_id,
            input_id=first.input_id,
            revision=first.revision,
            action="edit",
            text="Changed Agent goal",
        )
        expected = dict(
            command,
            submission=command["submission"]
            | {"goal": [dict(type="text", text="Changed Agent goal")]},
        )
        for table in (
            "personal_command_attachments",
            "personal_command_run_defaults",
            "personal_command_response_operators",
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
                "personal_command_response_operators",
                "provider_id",
                "test.changed",
                "object_id",
                edited.command_object_id,
            )
        with self.assertRaises(ObjectStoreIntegrityError):
            self.read_ordinary(queue, edited)

    def test_contextual_command_caught_insert_failure_rolls_back_capture(self):
        queue, conversation, command, profile = self.contextual_queue_fixture()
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
                    store._commands, "_insert_context", side_effect=RuntimeError("capture failed")
                ),
                self.assertRaisesRegex(RuntimeError, "capture failed"),
            ):
                store.put(record, content=raw)
            self.assertIsNone(store.get(record.input_id))
            self.assertEqual(store._events.list_events(), before)
            self.assertIsNone(store._commands._agent_reference(profile.preset_id, profile.revision))
        self.assertEqual(self.body_count(identity), 0)
        saved = self.capture_contextual(queue, conversation, command)
        self.assertEqual(self.read_ordinary(queue, saved), command)
