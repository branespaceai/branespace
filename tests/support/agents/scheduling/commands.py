"""Scheduled submissions retain native command fields and transactional rebuilds."""

from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.agents.scheduling.records import ScheduleConflict
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectStoreIntegrityError


class ScheduledCommandContract:
    def read_schedule_definition_set(self, saved):
        from branespace.data_layer.common.agent_custody.scheduling.definition_reads import (
            read_definitions,
        )
        from branespace.data_layer.common.agent_custody.scheduling.native import (
            ScheduleCollectionReader,
        )

        with self.provider.session(readonly=True) as session, session.read_snapshot():
            store = session.schedules
            definitions = {
                value.definition_id: store.definition(value.definition_id) for value in saved
            }
            engine = type(store).__module__.split(".")[2]
            with (
                patch.object(
                    store._definitions, "read", side_effect=AssertionError("per-definition read")
                ),
                patch.object(
                    session.structured_content,
                    "read",
                    side_effect=AssertionError("serialized read"),
                ),
            ):
                return read_definitions(ScheduleCollectionReader(store, engine), definitions)

    def test_schedule_definition_set_preserves_command_families_and_binding_alternatives(self):
        definition = self.schedule_definition()
        _, _, router, _ = self.router_queue_fixture()
        body = dict(router["submission"])
        body.pop("attachments", None)
        body.pop("attachment_egress_confirmed", None)
        body["read_requests"] = []
        empty = definition | {"family": "routing", "submission": body}
        first = self.capture_schedule(empty)
        # With no read requests the old reader does not require captured candidate
        # tool profiles; the set acquisition must retain that sparse semantics.
        self.assertEqual(self.read_schedule_definition_set((first,)), {first.definition_id: empty})
        _, _, tool, _ = self.tool_queue_fixture()
        expected = {first.definition_id: empty}
        saved = [first]
        for command in (dict(family="ordinary", submission=definition["submission"]), tool, router):
            body = dict(command["submission"])
            body.pop("attachments", None)
            body.pop("attachment_egress_confirmed", None)
            body["goal"] = [
                dict(type="text", text="First part"),
                dict(type="text", text="Ostrava 🌦️"),
            ]
            value = definition | {"family": command["family"], "submission": body}
            record = self.capture_schedule(value)
            expected[record.definition_id] = value
            saved.append(record)
        self.assertEqual(self.read_schedule_definition_set(saved), expected)

    def test_schedule_definition_set_rejects_native_field_and_binding_corruption(self):
        definition = self.schedule_definition()
        _, _, tool, profile = self.tool_queue_fixture()
        body = dict(tool["submission"])
        body.pop("attachments", None)
        body.pop("attachment_egress_confirmed", None)
        value = definition | {"family": "function_tools", "submission": body}
        record = self.capture_schedule(value)
        object_id = ObjectId.from_bytes(canonical_json_bytes(value)).value
        for table, column, changed in (
            ("personal_command_text_blocks", "block_text", "Changed native text"),
            ("personal_execution_read_requests", "maximum_call_count", 3),
            ("personal_execution_response_operators", "provider_id", "test.changed"),
        ):
            with self.subTest(table=table):
                with self.provider.session() as session, session.transaction():
                    self.native_update(session, table, column, changed, "object_id", object_id)
                with self.assertRaises((ScheduleConflict, ObjectStoreIntegrityError)):
                    self.read_schedule_definition_set((record,))
                with self.provider.session() as session, session.transaction() as scope:
                    session.schedules.rebuild(scope=scope)
                self.assertEqual(
                    self.read_schedule_definition_set((record,)), {record.definition_id: value}
                )
        binding = profile.document.function_tool_bindings.bindings[0]
        original_position = binding.payload["ordinal"]
        with self.provider.session() as session, session.transaction():
            self.native_update(
                session,
                "captured_tool_binding_references",
                "binding_position",
                original_position + 1,
                "binding_digest",
                binding.digest,
            )
        try:
            with self.assertRaises(ObjectStoreIntegrityError):
                self.read_schedule_definition_set((record,))
        finally:
            with self.provider.session() as session, session.transaction():
                self.native_update(
                    session,
                    "captured_tool_binding_references",
                    "binding_position",
                    original_position,
                    "binding_digest",
                    binding.digest,
                )
        self.assertEqual(
            self.read_schedule_definition_set((record,)), {record.definition_id: value}
        )

    def read_schedule_fields(self, saved):
        with (
            self.provider.session(readonly=True) as session,
            session.read_snapshot(),
            patch.object(
                session.structured_content,
                "read",
                side_effect=AssertionError("Serialized schedule read"),
            ),
        ):
            return session.schedules.definition_content(saved.definition_id)

    def test_schedule_command_families_read_relationally(self):
        definition = self.schedule_definition()
        _, _, tool, _ = self.tool_queue_fixture()
        _, _, router, _ = self.router_queue_fixture()
        commands = [dict(family="ordinary", submission=definition["submission"]), tool, router]
        for command in commands:
            body = dict(command["submission"])
            body.pop("attachments", None)
            body.pop("attachment_egress_confirmed", None)
            value = definition | {"family": command["family"], "submission": body}
            with self.subTest(family=command["family"]):
                saved = self.capture_schedule(value)
                self.assertEqual(self.read_schedule_fields(saved), value)
        self.assertFalse((self.home / "objects").exists())

    def test_schedule_command_corruption_and_rebuild_keep_history(self):
        first_body = self.schedule_definition()
        first = self.capture_schedule(first_body)
        # Reusing the same definition exercises repeated canonical definition events.
        same = self.capture_schedule(first_body, previous=first)
        changed_body = first_body | {
            "submission": first_body["submission"]
            | {"goal": [dict(type="text", text="Changed instructions 🧠")], "model_id": None}
        }
        latest = self.capture_schedule(changed_body, previous=same)
        identity = ObjectId.from_bytes(canonical_json_bytes(changed_body)).value
        for table, column in (
            ("personal_command_text_blocks", "block_text"),
            ("personal_ordinary_commands", "model_id"),
        ):
            with self.provider.session() as session, session.transaction():
                self.native_update(
                    session, table, column, "Changed projection", "object_id", identity
                )
            with self.assertRaises((ScheduleConflict, ObjectStoreIntegrityError)):
                self.read_schedule_fields(latest)
            with self.provider.session() as session, session.transaction() as scope:
                session.schedules.rebuild(scope=scope)
            self.assertEqual(self.read_schedule_fields(first), first_body)
            self.assertEqual(self.read_schedule_fields(latest), changed_body)
        with self.provider.session() as session, session.transaction():
            self.native_delete(session, "personal_ordinary_commands", "object_id", identity)
        with self.assertRaises(ObjectStoreIntegrityError):
            self.read_schedule_fields(latest)
        with self.provider.session() as session, session.transaction() as scope:
            session.schedules.rebuild(scope=scope)
        self.assertEqual(self.read_schedule_fields(latest), changed_body)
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
                identity,
            )

    def test_schedule_command_capture_failure_rolls_back_inside_writer(self):
        body = self.schedule_definition()
        raw = canonical_json_bytes(body)
        identity = str(uuid4())
        with self.provider.session() as session, session.transaction() as scope:
            before = session.events.list_events()
            with (
                patch.object(
                    session.schedules._definitions._commands,
                    "_insert_text",
                    side_effect=RuntimeError("scheduled command insert failed"),
                ),
                self.assertRaisesRegex(RuntimeError, "scheduled command insert failed"),
            ):
                session.schedules.save(identity, raw, state="paused", next_at=None, scope=scope)
            self.assertIsNone(session.schedules.get(identity))
            self.assertIsNone(session.branes.get_brane(identity))
            self.assertEqual(session.events.list_events(), before)
        self.assertEqual(self.body_count(ObjectId.from_bytes(raw)), 0)
        invalid = body | {"submission": body["submission"] | {"preset_revision": "rev_" + "f" * 32}}
        with self.provider.session() as session, session.transaction() as scope:
            with self.assertRaises(ObjectStoreIntegrityError):
                session.schedules.save(
                    identity,
                    canonical_json_bytes(invalid),
                    state="paused",
                    next_at=None,
                    scope=scope,
                )
            self.assertIsNone(session.branes.get_brane(identity))
        self.assertEqual(self.body_count(ObjectId.from_bytes(canonical_json_bytes(invalid))), 0)

    def test_schedule_command_failed_rebuild_restores_old_projection(self):
        body = self.schedule_definition()
        saved = self.capture_schedule(body)
        with self.provider.session() as session, session.transaction() as scope:
            with (
                patch.object(
                    session.schedules._definitions._commands,
                    "_insert_text",
                    side_effect=RuntimeError("scheduled rebuild failed"),
                ),
                self.assertRaisesRegex(RuntimeError, "scheduled rebuild failed"),
            ):
                session.schedules.rebuild(scope=scope)
            self.assertEqual(session.schedules.get(saved.schedule_id), saved)
            self.assertEqual(session.schedules.definition_content(saved.definition_id), body)
        self.assertEqual(self.read_schedule_fields(saved), body)
