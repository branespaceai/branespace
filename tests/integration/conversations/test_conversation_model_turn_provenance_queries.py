from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.conversations import (
    create_text_message,
    inspect_message_model_provenance,
    inspect_model_invocation_message_links,
    run_conversation_model_turn,
)
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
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
    def _completed_turn(self, root: Path, *, seed_text: str, input_text: str):
        app_home, plugin_source_root, _ = scoped_fixture(root)
        roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
        grant_scoped_model_infer(app_home, model_id="deterministic.echo")
        seed = create_text_message(
            home=app_home,
            plugin_source_roots=roots,
            text=seed_text,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            storage_provider=SQLiteConversationStorageProvider(database_path(app_home)),
        )
        with select_core_storage(app_home) as selected:
            turn = run_conversation_model_turn(
                storage_provider=selected.conversation_storage(),
                home=app_home,
                plugin_source_roots=roots,
                conversation_id=seed.conversation_id,
                input_text=input_text,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
        self.assertEqual(turn.state, "succeeded", turn.reason)
        return app_home, turn

    def test_missing_database_does_not_create_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / "missing-home"

            result = sqlite_message_provenance(app_home, "missing-message")

            self.assertEqual(result.database_error, "Conversation storage is unavailable.")
            self.assertFalse(app_home.exists())
            self.assertEqual(result.relation_count, 0)

    def test_unscoped_malformed_message_participant_is_not_disclosed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, turn = self._completed_turn(
                Path(tmpdir), seed_text="seed malformed", input_text="malformed relation text"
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

            result = sqlite_invocation_links(app_home, turn.terminal_event_id or "")

        self.assertIsNone(result.database_error)
        self.assertEqual(
            [r.relation_id for r in result.relations], [turn.output_provenance_relation_id]
        )
        self.assertNotIn(turn.input_provenance_relation_id, repr(result))
        self.assertNotIn("malformed relation text", repr(result))

    def test_invocation_participant_projection_substitution_withholds_results(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, turn = self._completed_turn(
                Path(tmpdir),
                seed_text="seed malformed event participant",
                input_text="malformed invocation anchor text",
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

            result = sqlite_invocation_links(app_home, turn.terminal_event_id or "")

        self.assertEqual(result.database_error, "Conversation storage is unavailable.")
        self.assertEqual(result.relations, ())
        self.assertEqual(result.relation_count, 0)
        self.assertNotIn("malformed invocation anchor text", repr(result))
        self.assertNotIn("scoped: malformed invocation anchor text", repr(result))


def sqlite_message_provenance(home: Path, message_id: str):
    return inspect_message_model_provenance(
        storage_provider=SQLiteConversationStorageProvider(database_path(home)),
        home=home,
        message_id=message_id,
    )


def sqlite_invocation_links(home: Path, terminal_event_id: str):
    return inspect_model_invocation_message_links(
        storage_provider=SQLiteConversationStorageProvider(database_path(home)),
        home=home,
        terminal_event_id=terminal_event_id,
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
