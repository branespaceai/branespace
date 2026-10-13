from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.agents.conversations import (
    create_text_message,
    inspect_message_model_provenance,
    inspect_model_invocation_message_links,
    run_conversation_model_turn,
)
from branespace.app.services.agents.conversations.messages.queries import MAX_CONVERSATION_LIMIT
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.conversations import selected as native_fixture
from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT
from tests.support.models.scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
    grant_scoped_model_infer,
    scoped_fixture,
)


class ConversationModelTurnProvenanceQueryTests(unittest.TestCase):
    def test_message_anchor_returns_input_and_output_provenance_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed provenance",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            turn = run_conversation_model_turn(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text="private input text",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            input_result = inspect_message_model_provenance(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                message_id=turn.user_message_id or "",
            )
            output_result = inspect_message_model_provenance(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                message_id=turn.model_output_message_id or "",
            )

        self.assertIsNone(input_result.database_error)
        self.assertTrue(input_result.found)
        self.assertEqual(input_result.relation_count, 1)
        self.assertEqual(
            input_result.relations[0].relation_type,
            "core.message.used_as_model_invocation_input",
        )
        self.assertEqual(input_result.relations[0].terminal_event_id, turn.terminal_event_id)
        self.assertEqual(input_result.relations[0].terminal_event.terminal_state, "completed")
        self.assertEqual(
            input_result.relations[0].terminal_event.selected_provider_id,
            SCOPED_MODEL_PROVIDER_ID,
        )
        self.assertEqual(output_result.relation_count, 1)
        self.assertEqual(
            output_result.relations[0].relation_type,
            "core.message.generated_by_model_invocation",
        )
        self.assertNotIn("private input text", repr(input_result))
        self.assertNotIn("scoped: private input text", repr(output_result))

    def test_invocation_anchor_returns_linked_input_and_output_messages(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed invocation",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            turn = run_conversation_model_turn(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text="invocation private text",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = inspect_model_invocation_message_links(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                terminal_event_id=turn.terminal_event_id or "",
            )

        self.assertIsNone(result.database_error)
        self.assertTrue(result.terminal_event.found)
        self.assertEqual(result.terminal_event.terminal_state, "completed")
        self.assertEqual(result.relation_count, 2)
        self.assertEqual(
            {relation.message_id for relation in result.relations},
            {turn.user_message_id, turn.model_output_message_id},
        )
        self.assertNotIn("invocation private text", repr(result))
        self.assertNotIn("scoped: invocation private text", repr(result))

    def test_message_anchor_filters_provenance_relations_before_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed noisy message",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            turn = run_conversation_model_turn(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text="noisy message private text",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            append_unrelated_relations(
                app_home,
                anchor_target_type="brane",
                anchor_target_id=turn.user_message_id or "",
                count=MAX_CONVERSATION_LIMIT + 1,
            )

            result = inspect_message_model_provenance(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                message_id=turn.user_message_id or "",
            )

        self.assertIsNone(result.database_error)
        self.assertEqual(result.relation_count, 1)
        self.assertEqual(
            result.relations[0].relation_id,
            turn.input_provenance_relation_id,
        )
        self.assertEqual(
            result.relations[0].relation_type,
            "core.message.used_as_model_invocation_input",
        )
        self.assertNotIn("noisy message private text", repr(result))

    def test_invocation_anchor_filters_provenance_relations_before_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed noisy invocation",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            turn = run_conversation_model_turn(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text="noisy invocation private text",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            append_unrelated_relations(
                app_home,
                anchor_target_type="event",
                anchor_target_id=turn.terminal_event_id or "",
                count=MAX_CONVERSATION_LIMIT + 1,
            )

            result = inspect_model_invocation_message_links(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                terminal_event_id=turn.terminal_event_id or "",
            )

        self.assertIsNone(result.database_error)
        self.assertEqual(result.relation_count, 2)
        self.assertEqual(
            {relation.relation_id for relation in result.relations},
            {
                turn.input_provenance_relation_id,
                turn.output_provenance_relation_id,
            },
        )
        self.assertEqual(
            {relation.message_id for relation in result.relations},
            {turn.user_message_id, turn.model_output_message_id},
        )
        self.assertNotIn("noisy invocation private text", repr(result))
        self.assertNotIn("scoped: noisy invocation private text", repr(result))

    def test_missing_database_does_not_create_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / "missing-home"

            result = inspect_message_model_provenance(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                message_id="missing-message",
            )

        self.assertEqual(result.database_error, "Conversation storage is unavailable.")
        self.assertFalse(app_home.exists())
        self.assertEqual(result.relation_count, 0)

    def test_non_message_anchor_discloses_no_brane_or_relations(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            created = create_text_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root),
                text="wrong type private text",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )

            result = inspect_message_model_provenance(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                message_id=created.conversation_id,
            )

        self.assertFalse(result.found)
        self.assertIsNone(result.type_error)
        self.assertIsNone(result.brane_type)
        self.assertEqual(result.relation_count, 0)
        self.assertNotIn("wrong type private text", repr(result))

    def test_unscoped_malformed_message_participant_is_not_disclosed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed malformed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            turn = run_conversation_model_turn(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text="malformed relation text",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    UPDATE relation_participants
                    SET role = 'not_message'
                    WHERE relation_id = ? AND role = 'message'
                    """,
                    (turn.input_provenance_relation_id,),
                )

            result = inspect_model_invocation_message_links(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                terminal_event_id=turn.terminal_event_id or "",
            )

        self.assertIsNone(result.database_error)
        self.assertEqual(
            [r.relation_id for r in result.relations], [turn.output_provenance_relation_id]
        )
        self.assertNotIn(turn.input_provenance_relation_id, repr(result))
        self.assertNotIn("malformed relation text", repr(result))

    def test_structurally_malformed_provenance_relation_reports_bounded_error(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed structurally malformed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            turn = run_conversation_model_turn(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text="structurally malformed private text",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    UPDATE relation_participants
                    SET position = 3
                    WHERE relation_id = ? AND role = 'model_invocation_event'
                    """,
                    (turn.input_provenance_relation_id,),
                )

            result = inspect_model_invocation_message_links(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                terminal_event_id=turn.terminal_event_id or "",
            )

        self.assertEqual(result.database_error, "Conversation storage is unavailable.")
        self.assertEqual(result.relations, ())
        self.assertEqual(result.relation_count, 0)
        self.assertNotIn("structurally malformed private text", repr(result))
        self.assertNotIn("scoped: structurally malformed private text", repr(result))

    def test_invocation_participant_projection_substitution_withholds_results(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed malformed event participant",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            turn = run_conversation_model_turn(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text="malformed invocation anchor text",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    UPDATE relation_participants
                    SET role = 'not_model_invocation_event'
                    WHERE relation_id = ? AND role = 'model_invocation_event'
                    """,
                    (turn.input_provenance_relation_id,),
                )

            result = inspect_model_invocation_message_links(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                terminal_event_id=turn.terminal_event_id or "",
            )

        self.assertEqual(result.database_error, "Conversation storage is unavailable.")
        self.assertEqual(result.relations, ())
        self.assertEqual(result.relation_count, 0)
        self.assertNotIn("malformed invocation anchor text", repr(result))
        self.assertNotIn("scoped: malformed invocation anchor text", repr(result))

    def test_terminal_target_projection_substitution_withholds_results(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed invalid event",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
            )
            turn = run_conversation_model_turn(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text="invalid event payload text",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            with closing(connect_database(database_path(app_home))) as connection:
                invalid_terminal_event_id = "invalid-terminal-event"
                connection.execute(
                    """
                    INSERT INTO events (id, event_type, actor_id, source, payload_json)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        invalid_terminal_event_id,
                        "kernel.model.invocation.completed",
                        "tester",
                        "kernel.model.invocation",
                        '{"invocation_id":"x"}',
                    ),
                )
                connection.execute(
                    """
                    UPDATE relation_participants
                    SET target_id = ?
                    WHERE relation_id = ? AND role = 'model_invocation_event'
                    """,
                    (invalid_terminal_event_id, turn.input_provenance_relation_id),
                )

            result = inspect_message_model_provenance(
                storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
                home=app_home,
                message_id=turn.user_message_id or "",
            )

        self.assertEqual(result.database_error, "Conversation storage is unavailable.")
        self.assertEqual(result.relations, ())
        self.assertEqual(result.relation_count, 0)
        self.assertNotIn("invalid event payload text", repr(result))


def append_unrelated_relations(
    app_home: Path,
    *,
    anchor_target_type: str,
    anchor_target_id: str,
    count: int,
) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        for index in range(count):
            source_event_id = f"noise-source-event-{index}"
            relation_id = f"noise-relation-{index}"
            peer_id = f"noise-peer-{index}"
            connection.execute(
                """
                INSERT INTO events (id, event_type, actor_id, source, payload_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    source_event_id,
                    "test.noise.created",
                    "tester",
                    "tests",
                    "{}",
                ),
            )
            connection.execute(
                """
                INSERT INTO relations (
                    id,
                    relation_type,
                    source_event_id,
                    created_at,
                    weight,
                    schema_version
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    relation_id,
                    "test.unrelated.noise",
                    source_event_id,
                    f"2000-01-01T00:00:{index % 60:02d}.{index:03d}Z",
                    1.0,
                    1,
                ),
            )
            connection.execute(
                """
                INSERT INTO branes (id, brane_type, source_event_id)
                VALUES (?, ?, ?)
                """,
                (
                    peer_id,
                    "test.noise.peer",
                    source_event_id,
                ),
            )
            connection.executemany(
                """
                INSERT INTO relation_participants (
                    relation_id,
                    position,
                    role,
                    target_type,
                    target_id
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    (
                        relation_id,
                        1,
                        "anchor",
                        anchor_target_type,
                        anchor_target_id,
                    ),
                    (
                        relation_id,
                        2,
                        "peer",
                        "brane",
                        peer_id,
                    ),
                ),
            )


class SelectedModelProvenanceContract:
    def test_foreign_message_scope_precedes_limits_in_both_directions(self):
        self.seed()
        _, _, foreign = self.foreign_conversation()
        self.link(
            foreign.message_id,
            self.model.id,
            "core.message.used_as_model_invocation_input",
            count=100,
        )
        expected = []
        for relation_type in (
            "core.message.used_as_model_invocation_input",
            "core.message.generated_by_model_invocation",
        ):
            expected.extend(self.link(self.created["message_id"], self.model.id, relation_type))
        inspected = self.command("provenance", "invocation", self.model.id)
        self.assertIsNone(inspected["database_error"])
        self.assertEqual(
            {r["relation_id"] for r in inspected["relations"]}, {r.id for r in expected}
        )
        self.assertNotIn(foreign.message_id, repr(inspected))
        hidden = self.command("provenance", "message", foreign.message_id)
        self.assertFalse(hidden["found"])
        self.assertIsNone(hidden["database_error"])
        self.assertEqual(hidden["relations"], [])

    def test_private_relation_types_share_one_ordered_result_limit(self):
        self.seed()
        relations = []
        for relation_type in (
            "core.message.used_as_model_invocation_input",
            "core.message.generated_by_model_invocation",
        ):
            relations.extend(
                self.link(self.created["message_id"], self.model.id, relation_type, count=60)
            )
        expected = sorted(relations, key=lambda relation: (relation.created_at, relation.id))[:100]
        inspected = self.command("provenance", "invocation", self.model.id)
        self.assertIsNone(inspected["database_error"])
        self.assertEqual(
            [r["relation_id"] for r in inspected["relations"]], [r.id for r in expected]
        )
        self.assertEqual(inspected["relation_count"], 100)

    def test_invalid_canonical_terminal_payload_and_inconsistent_state_are_bounded(self):
        from tests.support.conversations.events import model_terminal_payload

        self.seed()
        for payload in (
            {"private": "private malformed terminal"},
            model_terminal_payload(terminal_state="failed"),
        ):
            with self.provider.session() as session, session.transaction() as scope:
                session.require_participants(scope)
                invalid = session.events.append(
                    event_type="kernel.model.invocation.completed",
                    actor_id="fixture",
                    source="kernel.model.invocation",
                    payload=payload,
                )
            self.link(
                self.created["message_id"],
                invalid.id,
                "core.message.used_as_model_invocation_input",
            )
            inspected = self.command("provenance", "invocation", invalid.id)
            self.assertIsNone(inspected["database_error"])
            self.assertEqual(
                inspected["terminal_event"]["event_error"], "terminal event payload invalid"
            )
            self.assertEqual(inspected["relation_count"], 1)
            self.assertNotIn("private malformed terminal", repr(inspected))

    def test_canonical_relation_substitution_withholds_both_directions(self):
        from dataclasses import replace
        from json import loads

        self.seed()
        relation = self.link(
            self.created["message_id"], self.model.id, "core.message.used_as_model_invocation_input"
        )[0]

        def configure(session, index, readonly):
            original = session.events.get_event

            def read(event_id):
                event = original(event_id)
                return (
                    replace(
                        event, payload={**event.payload, "relation_type": "invalid.substitution"}
                    )
                    if event_id == relation.source_event_id
                    else event
                )

            session.events.get_event = read

        for direction, anchor in (
            ("message", self.created["message_id"]),
            ("invocation", self.model.id),
        ):
            code, output, error = self.with_provider(
                native_fixture.SessionIntercept(self.provider, configure),
                "provenance",
                direction,
                anchor,
            )
            self.assertEqual((code, error), (0, ""))
            inspected = loads(output)
            self.assertEqual(inspected["database_error"], "Conversation storage is unavailable.")
            self.assertEqual(inspected["relations"], [])

    def test_ambiguous_parent_does_not_authorize_message_disclosure(self):
        from branespace.app.services.agents.conversations.messages.storage import registry_for
        from branespace.kernel.domain.substrate.branes import (
            RelationParticipant,
            RelationTargetType,
        )

        self.seed()
        foreign, _, message = self.foreign_conversation()
        self.link(message.message_id, self.model.id, "core.message.used_as_model_invocation_input")
        with self.provider.session() as session, session.transaction() as scope:
            registry_for(session).create_relation_in_current_transaction(
                scope=scope,
                relation_type="core.conversation.has_message",
                actor_id=None,
                participants=(
                    RelationParticipant(
                        "conversation", RelationTargetType.BRANE, self.created["conversation_id"], 1
                    ),
                    RelationParticipant("message", RelationTargetType.BRANE, message.message_id, 2),
                ),
            )
        self.assertFalse(self.command("provenance", "message", message.message_id)["found"])
        self.assertEqual(self.command("provenance", "invocation", self.model.id)["relations"], [])

    def test_read_cleanup_failure_withholds_provenance(self):
        from contextlib import contextmanager
        from json import loads

        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        self.seed()
        self.link(
            self.created["message_id"], self.model.id, "core.message.used_as_model_invocation_input"
        )

        def configure(session, index, readonly):
            original = session.read_snapshot

            @contextmanager
            def snapshot():
                with original():
                    yield
                raise TransactionRollbackOutcomeUnknownError("private cleanup diagnostic")

            session.read_snapshot = snapshot

        head = self.event_head()
        for direction, anchor in (
            ("message", self.created["message_id"]),
            ("invocation", self.model.id),
        ):
            code, output, error = self.with_provider(
                native_fixture.SessionIntercept(self.provider, configure),
                "provenance",
                direction,
                anchor,
            )
            self.assertEqual((code, error), (0, ""))
            self.assertNotIn("private cleanup diagnostic", output)
            inspected = loads(output)
            self.assertEqual(inspected["database_error"], "Conversation storage is unavailable.")
            self.assertEqual(inspected["relations"], [])
        self.assertEqual(self.event_head(), head)

    def test_cli_inspects_both_model_provenance_directions_without_writes(self):
        self.seed()
        relation = self.link(
            self.created["message_id"],
            self.model.id,
            "core.message.used_as_model_invocation_input",
        )[0]
        head = self.event_head()
        for direction, anchor in (
            ("message", self.created["message_id"]),
            ("invocation", self.model.id),
        ):
            inspected = self.command("provenance", direction, anchor)
            self.assertIsNone(inspected["database_error"])
            self.assertEqual(inspected["relation_count"], 1)
            self.assertEqual(inspected["relations"][0]["relation_id"], relation.id)
            self.assertEqual(
                inspected["relations"][0]["terminal_event"]["terminal_state"], "completed"
            )
            self.assertNotIn("private provenance seed", repr(inspected))
        self.assertEqual(self.event_head(), head)


class SQLiteSelectedModelProvenanceTests(
    SelectedModelProvenanceContract, native_fixture.SQLiteProvenanceFixture
):
    pass


class PostgreSQLSelectedModelProvenanceTests(
    SelectedModelProvenanceContract, native_fixture.PostgreSQLProvenanceFixture
):
    pass


if __name__ == "__main__":
    unittest.main()
