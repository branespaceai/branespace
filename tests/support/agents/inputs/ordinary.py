"""Ordinary intent reads native fields and retains exact profile references."""

from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.substrate.objects import ObjectId, ObjectStoreIntegrityError


class OrdinaryCommandContract:
    def enqueue_command(self, queue, conversation, command):
        return queue.enqueue(
            session_id=conversation.conversation_id,
            input_id=str(uuid4()),
            mode="queue",
            command=command,
        )

    def read_ordinary(self, queue, saved):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            content_type = type(session.structured_content)
        with patch.object(content_type, "read", side_effect=AssertionError("JSON read")):
            return queue.command(saved)

    def test_ordinary_command_preserves_presence_and_unicode_without_json_reads(self):
        queue, conversation, command = self.personal_queue_fixture()
        for optional in (
            {},
            dict(
                model_id=None,
                attachments=[],
                attachment_egress_confirmed=False,
                sequential_preset_id=None,
                sequential_preset_revision=None,
                run_defaults=None,
            ),
            dict(model_id="alternate-model"),
        ):
            candidate = dict(command, submission=command["submission"] | optional)
            candidate["submission"]["goal"] = [dict(type="text", text="🧠" * 4096)]
            for surface in (
                None,
                {},
                {"authority_scope": "test:command-content"},
                dict(
                    authority_scope="test:command-content",
                    shell_origin="http://127.0.0.1:5173",
                    presenter_session_id=str(uuid4()),
                ),
            ):
                body = candidate if surface is None else candidate | {"surface": surface}
                saved = self.enqueue_command(queue, conversation, body)
                self.assertEqual(self.read_ordinary(queue, saved), body)
                with queue.transaction() as store:
                    store.advance(saved, state="removed")
        self.assertFalse((self.home / "objects").exists())

    def test_ordinary_command_corruption_missing_rows_and_rebuild_preserve_revisions(self):
        queue, conversation, command = self.personal_queue_fixture()
        first = self.enqueue_command(queue, conversation, command)
        edited = queue.edit(
            session_id=conversation.conversation_id,
            input_id=first.input_id,
            revision=first.revision,
            action="edit",
            text="Revised native goal",
        )
        with self.provider.session() as session, session.transaction():
            self.native_update(
                session,
                "personal_command_text_blocks",
                "block_text",
                "Tampered",
                "object_id",
                edited.command_object_id,
            )
        with self.assertRaises(ObjectStoreIntegrityError):
            self.read_ordinary(queue, edited)
        with queue.transaction() as store:
            store.rebuild_commands(edited.input_id)
        self.assertEqual(
            self.read_ordinary(queue, edited)["submission"]["goal"][0]["text"],
            "Revised native goal",
        )
        # Rebuild includes old revisions, not just the current command.
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.personal_inputs._commands.read(
                    brane_id=first.input_id, object_id=ObjectId(first.command_object_id)
                ),
                command,
            )
        with self.provider.session() as session, session.transaction():
            self.native_delete(
                session, "personal_ordinary_commands", "object_id", edited.command_object_id
            )
        with self.assertRaises(ObjectStoreIntegrityError):
            self.read_ordinary(queue, edited)
        with queue.transaction() as store:
            store.rebuild_commands(edited.input_id)
        self.assertEqual(
            self.read_ordinary(queue, edited)["submission"]["goal"][0]["text"],
            "Revised native goal",
        )

    def test_ordinary_command_native_constraints_and_exact_profile_fact(self):
        queue, conversation, command = self.personal_queue_fixture()
        saved = self.enqueue_command(queue, conversation, command)
        for table, column, value in (
            ("personal_ordinary_commands", "model_id_present", 2),
            ("personal_ordinary_commands", "model_id", "unrecorded-override"),
            ("personal_command_text_blocks", "position", 0),
            ("personal_command_text_blocks", "block_text", "x" * 16385),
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
            self.assertRaises(self.constraint_error),
            session.transaction(),
        ):
            self.native_update(
                session,
                "personal_ordinary_commands",
                "profile_revision",
                "rev_" + "f" * 32,
                "object_id",
                saved.command_object_id,
            )
        with (
            self.provider.session() as session,
            self.assertRaises(ObjectStoreIntegrityError),
            session.transaction(),
        ):
            # An existing unrelated event must not satisfy a profile proof just because its FK exists.
            self.native_update(
                session,
                "captured_model_profile_revisions",
                "source_event_id",
                session.events.list_events()[-1].id,
                "revision",
                command["submission"]["preset_revision"],
            )
            session.personal_inputs._commands.read(
                brane_id=saved.input_id, object_id=ObjectId(saved.command_object_id)
            )
        self.assertEqual(self.read_ordinary(queue, saved), command)

    def test_ordinary_capture_after_profile_edit_retains_exact_historical_selection(self):
        from branespace.kernel.services.composition_presets.agent_run import (
            AgentRunCompositionPresetService,
        )

        queue, conversation, command = self.personal_queue_fixture()
        with self.provider.session() as session:
            profile = session.presets.get(command["submission"]["preset_id"])
            AgentRunCompositionPresetService(
                presets=session.presets, events=session.events, transactions=session.transactions
            ).replace(
                preset_id=profile.preset_id,
                expected_revision=profile.revision,
                document=replace(
                    profile.document,
                    display_name="Edited after capture",
                    model_id="different-model",
                ),
                timestamp="2026-10-16T12:01:00.000Z",
                command_origin="local.cli",
                actor_id=None,
            )
        saved = self.enqueue_command(queue, conversation, command)
        self.assertEqual(self.read_ordinary(queue, saved), command)

    def test_ordinary_rebuild_failure_rolls_back_every_revision(self):
        queue, conversation, command = self.personal_queue_fixture()
        first = self.enqueue_command(queue, conversation, command)
        edited = queue.edit(
            session_id=conversation.conversation_id,
            input_id=first.input_id,
            revision=first.revision,
            action="edit",
            text="Revised command",
        )
        with self.provider.session() as session, session.transaction():
            for record in (first, edited):
                self.native_delete(
                    session, "personal_ordinary_commands", "object_id", record.command_object_id
                )
        with queue.transaction() as store:
            rebuild = store._commands
            publish = rebuild.publish
            calls = []

            def fail_second(**values):
                result = publish(**values)
                calls.append(result.object_id)
                if len(calls) == 2:
                    raise RuntimeError("injected rebuild failure")
                return result

            # A caller may catch a local failure and commit unrelated work. All
            # earlier rebuilt revisions still need to return to their prior state.
            with (
                patch.object(rebuild, "publish", side_effect=fail_second),
                self.assertRaisesRegex(RuntimeError, "injected rebuild failure"),
            ):
                store.rebuild_commands(first.input_id)
            self.assertEqual(len(calls), 2)
            for record in (first, edited):
                with self.assertRaises(ObjectStoreIntegrityError):
                    rebuild.read(
                        brane_id=first.input_id, object_id=ObjectId(record.command_object_id)
                    )
        with self.assertRaises(ObjectStoreIntegrityError):
            self.read_ordinary(queue, edited)
        with queue.transaction() as store:
            store.rebuild_commands(first.input_id)
        self.assertEqual(
            self.read_ordinary(queue, edited)["submission"]["goal"][0]["text"], "Revised command"
        )
