"""Router input capture preserves unresolved destination and binding alternatives."""

from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.agents.presets.routing_presets import (
    RoutingProfileCandidate,
    RoutingProfileDocument,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
    sequential_preset_snapshot_payload,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInput
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectStoreIntegrityError
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.services.composition_presets.routing import RoutingProfileCommands


class RoutingCommandContract:
    def router_queue_fixture(self):
        queue, conversation, tool_command, tool = self.tool_queue_fixture()
        changed_binding = SavedToolBinding(
            dict(tool.document.function_tool_bindings.bindings[0].payload)
            | {"tool_options_snapshot_id": str(uuid4())}
        )
        alternative = replace(
            tool,
            preset_id="preset_" + uuid4().hex,
            revision="rev_" + uuid4().hex,
            document=replace(
                tool.document, function_tool_bindings=SavedToolBindingSet((changed_binding,))
            ),
        )
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
                source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                actor_id=None,
                payload=sequential_preset_snapshot_payload(alternative, command_origin="local.cli"),
            )
            session.agent_profile_presets.create(
                preset_id=alternative.preset_id,
                document=alternative.document,
                revision=alternative.revision,
                timestamp=alternative.created_at,
            )
        document = RoutingProfileDocument(
            "Saved router",
            "test.router",
            "test.router.plugin",
            "sha256:" + "1" * 64,
            "sha256:" + "2" * 64,
            None,
            tuple(
                RoutingProfileCandidate(
                    alias,
                    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
                    p.preset_id,
                    p.revision,
                    "Use when suitable",
                )
                for alias, p in (("first", tool), ("second", alternative))
            ),
            "second",
        )
        with self.provider.session() as session:
            created = RoutingProfileCommands(
                profiles=session.routing_profiles, events=session.events, transactions=session
            ).mutate(
                operation="create",
                profile_id="preset_" + uuid4().hex,
                document=document,
                expected_revision=None,
                timestamp=tool.created_at,
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
        body = {
            k: v
            for k, v in tool_command["submission"].items()
            if k not in {"preset_id", "expected_revision"}
        }
        body.update(
            router_profile_id=created.record.profile_id, expected_revision=created.record.revision
        )
        return queue, conversation, dict(family="routing", submission=body), created.record

    def test_saved_router_uses_relational_fields_and_exact_destinations(self):
        _, _, _, profile = self.router_queue_fixture()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            store = session.routing_profiles
            self.assertEqual(store.get(profile.profile_id), profile)
            fields = store._fields
            rows = fields._candidates(profile.profile_id)
            self.assertEqual([row["alias"] for row in rows], ["first", "second"])
            self.assertTrue(all(row["model_revision"] is None for row in rows))
            self.assertEqual(
                [row["sequential_revision"] for row in rows],
                [item.preset_revision for item in profile.document.candidates],
            )
            self.assertNotIn("record_json", fields._root(profile.profile_id))

    def test_router_command_reopens_without_serialized_command_reads(self):
        queue, conversation, command, _ = self.router_queue_fixture()
        saved = self.capture_contextual(queue, conversation, command)
        self.assertEqual(self.read_ordinary(queue, saved), command)

    def replace_router(self, profile, document):
        with self.provider.session() as session:
            return (
                RoutingProfileCommands(
                    profiles=session.routing_profiles, events=session.events, transactions=session
                )
                .mutate(
                    operation="replace",
                    profile_id=profile.profile_id,
                    document=document,
                    expected_revision=profile.revision,
                    timestamp="2026-10-16T12:01:00.000Z",
                    command_origin="local.cli",
                    actor_id="local.node.operator",
                )
                .record
            )

    def test_router_command_preserves_optional_fields_and_basic_destination(self):
        from branespace.kernel.domain.agents.presets.composition_presets import (
            AGENT_RUN_COMPOSITION_PRESET_FAMILY,
        )
        from tests.support.substrate.structured_content import create_managed_command

        queue, conversation, command, profile = self.router_queue_fixture()
        with self.provider.session() as session, session.transaction() as scope:
            basic = create_managed_command(session, scope)
        current = self.replace_router(
            profile,
            replace(
                profile.document,
                candidates=(
                    RoutingProfileCandidate(
                        "basic",
                        AGENT_RUN_COMPOSITION_PRESET_FAMILY,
                        basic.preset_id,
                        basic.preset_revision,
                        "",
                    ),
                ),
                fallback_alias=None,
            ),
        )
        body = {
            k: v
            for k, v in command["submission"].items()
            if k
            not in {
                "read_requests",
                "response_construction",
                "attachments",
                "attachment_egress_confirmed",
            }
        }
        body["expected_revision"] = current.revision
        for changes in (
            {},
            {
                "read_requests": [],
                "response_construction": None,
                "attachments": [],
                "attachment_egress_confirmed": False,
            },
        ):
            value = dict(command, submission=body | changes, surface={})
            saved = self.capture_contextual(queue, conversation, value)
            self.assertEqual(self.read_ordinary(queue, saved), value)
            with queue.transaction() as store:
                store.advance(saved, state="removed")
        self.assertFalse((self.home / "objects").exists())

    def test_router_command_keeps_historical_candidate_binding_alternatives(self):
        queue, conversation, command, profile = self.router_queue_fixture()
        changed = self.replace_router(
            profile, replace(profile.document, candidates=(profile.document.candidates[1],))
        )
        original = self.capture_contextual(queue, conversation, command)
        self.assertEqual(self.read_ordinary(queue, original), command)
        with queue.transaction() as store:
            self.assertEqual(
                len(store._commands._execution._binding_links(original.command_object_id)), 2
            )
            store.advance(original, state="removed")
        updated = dict(
            command, submission=command["submission"] | {"expected_revision": changed.revision}
        )
        current = self.capture_contextual(queue, conversation, updated)
        self.assertEqual(self.read_ordinary(queue, current), updated)
        with queue.transaction() as store:
            self.assertEqual(
                len(store._commands._execution._binding_links(current.command_object_id)), 1
            )
            self.assertEqual(
                store._commands.read(
                    brane_id=original.input_id, object_id=ObjectId(original.command_object_id)
                ),
                command,
            )

    def test_router_command_constraints_and_exact_router_witness(self):
        queue, conversation, command, profile = self.router_queue_fixture()
        saved = self.capture_contextual(queue, conversation, command)
        for table, column, value in (
            ("personal_router_commands", "profile_revision", "rev_" + "f" * 32),
            ("personal_execution_read_bindings", "binding_digest", "sha256:" + "f" * 64),
            ("personal_execution_read_bindings", "request_position", 2),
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
        with (
            self.provider.session() as session,
            self.assertRaises(ObjectStoreIntegrityError),
            session.transaction(),
        ):
            self.native_update(
                session,
                "captured_routing_profile_revisions",
                "source_event_id",
                session.events.list_events()[-1].id,
                "revision",
                profile.revision,
            )
            session.personal_inputs._commands.read(
                brane_id=saved.input_id, object_id=ObjectId(saved.command_object_id)
            )
        self.assertEqual(self.read_ordinary(queue, saved), command)

    def test_router_command_missing_alternative_and_children_fail_until_rebuilt(self):
        queue, conversation, command, _ = self.router_queue_fixture()
        first = self.capture_contextual(queue, conversation, command)
        edited = queue.edit(
            session_id=conversation.conversation_id,
            input_id=first.input_id,
            revision=first.revision,
            action="edit",
            text="Changed routed goal",
        )
        expected = dict(
            command,
            submission=command["submission"]
            | {"goal": [dict(type="text", text="Changed routed goal")]},
        )
        with self.provider.session() as session, session.transaction():
            links = session.personal_inputs._commands._execution._binding_links(
                edited.command_object_id
            )
            self.native_delete(
                session,
                "personal_execution_read_bindings",
                "binding_digest",
                links[0]["binding_digest"],
            )
        # The serialized intent has the same binding ID; the missing alternative must still fail.
        with self.assertRaisesRegex(ObjectStoreIntegrityError, "alternatives differ"):
            self.read_ordinary(queue, edited)
        with queue.transaction() as store:
            store.rebuild_commands(first.input_id)
        for table in (
            "personal_router_commands",
            "personal_execution_read_arguments",
            "personal_execution_response_operators",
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

    def test_router_command_failed_capture_rolls_back_all_candidate_references(self):
        queue, conversation, command, profile = self.router_queue_fixture()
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
                    side_effect=RuntimeError("routing capture failed"),
                ),
                self.assertRaisesRegex(RuntimeError, "routing capture failed"),
            ):
                store.put(record, content=raw)
            self.assertIsNone(store.get(record.input_id))
            self.assertEqual(store._events.list_events(), before)
            with self.assertRaises(ObjectStoreIntegrityError):
                store._commands._execution._profile("routing", profile.profile_id, profile.revision)
            for candidate in profile.document.candidates:
                retained, _ = store._commands._execution._tool_profile(
                    candidate.preset_id, candidate.preset_revision
                )
                self.assertEqual(retained.preset_id, candidate.preset_id)
        self.assertEqual(self.body_count(identity), 0)
        command["submission"]["read_requests"][0]["binding_id"] = str(uuid4())
        with self.assertRaises(ObjectStoreIntegrityError):
            self.capture_contextual(queue, conversation, command)
        self.assertEqual(self.body_count(ObjectId.from_bytes(canonical_json_bytes(command))), 0)


def persist_synthetic_router(service, profile):
    """Give the existing synthetic routing-decision fixture a real saved snapshot."""
    document = RoutingProfileDocument(
        "Fixture router",
        profile.document.router_provider_id,
        "fixture.router.plugin",
        "sha256:" + "1" * 64,
        "sha256:" + "2" * 64,
        None,
        profile.document.candidates,
        profile.document.fallback_alias,
    )
    with service._execution.provider.session() as session:
        return (
            RoutingProfileCommands(
                profiles=session.routing_profiles,
                events=session.events,
                transactions=session,
                revision_factory=lambda: profile.revision,
            )
            .mutate(
                operation="create",
                profile_id=profile.profile_id,
                document=document,
                expected_revision=None,
                timestamp="2026-10-17T12:00:00.000Z",
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
            .record
        )
