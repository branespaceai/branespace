from __future__ import annotations

import unittest

from branespace.kernel.domain.substrate.branes import (
    RelationParticipant,
    RelationTargetType,
)
from tests.support.conversations import selected as native_fixture
from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT


class SelectedTurnStepContract:
    def test_one_native_snapshot_prevents_a_mixed_chain_during_concurrent_write(self):
        from json import loads
        from threading import Event, Thread

        from branespace.app.services.agents.conversations.messages.storage import registry_for

        self.chain()
        extra = self.command(
            "append-text-message",
            self.created["conversation_id"],
            "--plugin-source-root",
            str(CONVERSATION_PLUGIN_SOURCE_ROOT),
            "--text",
            "concurrent private input",
        )
        ready = Event()
        failures = []

        def write():
            try:
                with self.provider.session() as session, session.transaction() as scope:
                    session.require_participants(scope)
                    registry_for(session).create_relation_in_current_transaction(
                        scope=scope,
                        relation_type="core.message.used_as_model_invocation_input",
                        actor_id=None,
                        participants=(
                            RelationParticipant(
                                "message", RelationTargetType.BRANE, extra["message_id"], 1
                            ),
                            RelationParticipant(
                                "model_invocation_event",
                                RelationTargetType.EVENT,
                                self.follow_up.id,
                                2,
                            ),
                        ),
                    )
                    ready.set()
            except Exception as error:
                failures.append(type(error).__name__)
                ready.set()

        writer = Thread(target=write, daemon=True)

        def configure(session, index, readonly):
            original = session.relations.list_relations_for_target_by_types

            def read(**values):
                result = original(**values)
                if writer.ident is None:
                    writer.start()
                    self.assertTrue(
                        ready.wait(5), "native writer did not reach its commit boundary"
                    )
                return result

            session.relations.list_relations_for_target_by_types = read

        intercepted = native_fixture.SessionIntercept(self.provider, configure)
        try:
            code, output, error = self.with_provider(intercepted, *self.chain_arguments())
        finally:
            if writer.ident is not None:
                writer.join(8)
        self.assertFalse(writer.is_alive())
        self.assertEqual(failures, [])
        self.assertEqual((code, error), (0, ""))
        self.assertEqual(intercepted.sessions, [True])
        inspected = loads(output)
        self.assertIsNone(inspected["database_error"])
        self.assertEqual(inspected["follow_up_input_message_ids"], [self.result["message_id"]])
        later = self.command(*self.chain_arguments())
        self.assertEqual(
            set(later["follow_up_input_message_ids"]),
            {self.result["message_id"], extra["message_id"]},
        )

    def test_forged_early_or_late_relation_withholds_the_entire_chain(self):
        from dataclasses import replace
        from json import loads

        self.chain()
        head = self.event_head()
        for source_id in (
            self.recorded["relation_source_event_id"],
            self.input_relation.source_event_id,
        ):

            def configure(session, index, readonly, source_id=source_id):
                original = session.events.get_event

                def read(event_id):
                    event = original(event_id)
                    return (
                        replace(
                            event,
                            payload={**event.payload, "relation_type": "invalid.substitution"},
                        )
                        if event_id == source_id
                        else event
                    )

                session.events.get_event = read

            code, output, error = self.with_provider(
                native_fixture.SessionIntercept(self.provider, configure), *self.chain_arguments()
            )
            self.assertEqual((code, error), (0, ""))
            inspected = loads(output)
            self.assertEqual(inspected["database_error"], "Conversation storage is unavailable.")
            self.assertEqual(inspected["causality_relations"], [])
            self.assertEqual(inspected["capability_result_message_ids"], [])
            self.assertEqual(inspected["follow_up_input_message_ids"], [])
            self.assertFalse(inspected["model_invocation_event"]["found"])
            self.assertFalse(inspected["trace_event"]["found"])
        self.assertEqual(self.event_head(), head)

    def test_failed_snapshot_cleanup_withholds_the_entire_chain(self):
        from contextlib import contextmanager
        from json import loads

        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        self.chain()

        def configure(session, index, readonly):
            original = session.read_snapshot

            @contextmanager
            def snapshot():
                with original():
                    yield
                raise TransactionRollbackOutcomeUnknownError("private cleanup diagnostic")

            session.read_snapshot = snapshot

        code, output, error = self.with_provider(
            native_fixture.SessionIntercept(self.provider, configure), *self.chain_arguments()
        )
        self.assertEqual((code, error), (0, ""))
        self.assertNotIn("private cleanup diagnostic", output)
        inspected = loads(output)
        self.assertEqual(inspected["database_error"], "Conversation storage is unavailable.")
        self.assertEqual(inspected["causality_relations"], [])
        self.assertEqual(inspected["capability_result_message_ids"], [])
        self.assertEqual(inspected["follow_up_input_message_ids"], [])


class SQLiteSelectedTurnStepTests(SelectedTurnStepContract, native_fixture.SQLiteProvenanceFixture):
    pass


class PostgreSQLSelectedTurnStepTests(
    SelectedTurnStepContract, native_fixture.PostgreSQLProvenanceFixture
):
    pass


if __name__ == "__main__":
    unittest.main()
