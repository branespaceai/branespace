"""Native personal restoration separates worker custody from historical turns."""

import os
import sqlite3
import unittest
from contextlib import closing
from dataclasses import asdict
from datetime import UTC, datetime
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.conversations import append_text_message
from branespace.app.services.agents.sessions.lifecycle.session_mutations import create_session
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.kernel.domain.agents.sessions.session_run_limits import accepted_turn_event_payload
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    AgentSessionTurnValidationError,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.services.branes.service import BraneRegistryService
from tests.integration.substrate.persistence import test_personal_turn_storage as turns
from tests.integration.substrate.restore.sqlite import test_personal_restore as restore
from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT


@unittest.skipUnless(os.name == "posix", "personal recovery requires POSIX custody")
class PersonalTurnRecoveryTests(unittest.TestCase):
    create = restore.SQLitePersonalRestoreTests.create
    prepare = restore.SQLitePersonalRestoreTests.prepare
    apply = restore.SQLitePersonalRestoreTests.apply
    initialize = turns.PersonalTurnContract.initialize
    args = turns.PersonalTurnContract.args
    claim = turns.PersonalTurnContract.claim

    def setUp(self):
        restore.SQLitePersonalRestoreTests.setUp(self)
        self.storage = self.selected.conversation_storage()
        self.initialize()

    def new_turn(self, conversation_id=None):
        conversation_id = (
            conversation_id
            or create_session(
                app_home=self.home,
                storage_provider=self.storage,
                clock=lambda: datetime(2026, 10, 6, 12, tzinfo=UTC),
                authority_scope="personal-native-proof",
                idempotency_key=str(uuid4()),
                actor_id="local.node.operator",
                origin="local.http",
            ).session.session_id
        )
        message = append_text_message(
            home=self.home,
            storage_provider=self.storage,
            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
            conversation_id=conversation_id,
            text="Synthetic retained prompt",
            command_origin="local.cli",
        )
        selection = AgentSessionTurnSelection(
            "preset_" + "a" * 32,
            "rev_" + "b" * 32,
            "Native personal proof",
            "example.agent",
            "example.agent",
            "example.model",
            "example.model",
            "synthetic",
        )
        with self.storage.session() as session, session.transaction() as scope:
            graph = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            turn = graph.create_brane_in_current_transaction(
                scope=scope, brane_type="core.conversation.turn", actor_id="local.node.operator"
            )
            event = session.events.append(
                event_type="kernel.conversation.turn.accepted",
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=accepted_turn_event_payload(
                    dict(
                        turn_id=turn.id,
                        conversation_id=conversation_id,
                        submitted_message_id=message.message_id,
                        submitted_content_object_id=message.content_object_id,
                        execution_profile=turns.PROFILE,
                        command_origin="local.http",
                        **{
                            key: value
                            for key, value in asdict(selection).items()
                            if key != "preset_display_name"
                        },
                        conversation_authority_agent_provider_id=selection.agent_provider_id,
                        conversation_authority_agent_provider_plugin_id=selection.agent_provider_plugin_id,
                        web_presenter_session_id=None,
                        attachments=[],
                        attachment_egress_confirmed=False,
                    )
                ),
            )
            record = AgentSessionTurnRecord(
                turn_id=turn.id,
                conversation_id=conversation_id,
                submitted_message_id=message.message_id,
                submitted_content_object_id=message.content_object_id,
                selection=selection,
                state="queued",
                revision=1,
                command_origin="local.http",
                accepted_event_id=event.id,
                accepted_event_sequence=event.sequence,
                latest_event_id=event.id,
                latest_event_sequence=event.sequence,
                reason_code="accepted",
                reason="Accepted.",
                created_at=turns.STAMP,
                updated_at=turns.STAMP,
                execution_profile=turns.PROFILE,
            )
            return session.personal_turns.insert_queued(record, **self.args(scope))

    def restore_turn(self):
        historical = self.new_turn()
        self.create()
        self.apply(self.prepare())
        self.storage = select_core_storage(self.home).conversation_storage()
        return historical

    def test_historical_turn_remains_visible_but_cannot_be_dispatched(self):
        historical = self.restore_turn()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.personal_turns.get(historical.turn_id, **self.args()), historical
            )
            self.assertIsNone(session.personal_turns.next_queued(**self.args()))
            self.assertIsNone(
                session.personal_turns.active_for_conversation(
                    historical.conversation_id, **self.args()
                )
            )
        with self.assertRaises(AgentSessionTurnValidationError):
            self.claim(historical)
        fresh = self.new_turn(historical.conversation_id)
        running = self.claim(fresh)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.personal_turns.get(historical.turn_id, **self.args()), historical
            )
            self.assertEqual(
                session.personal_turns.list_running(limit=100, **self.args()), (running,)
            )

    def test_current_conversation_fence_ignores_old_work_but_still_allows_only_one_new_turn(self):
        historical = self.restore_turn()
        fresh = self.new_turn(historical.conversation_id)
        with self.assertRaises(ConversationStorageError):
            self.new_turn(historical.conversation_id)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.personal_turns.next_queued(**self.args()), fresh)
            self.assertEqual(
                session.personal_turns.active_for_conversation(
                    historical.conversation_id, **self.args()
                ),
                fresh,
            )
            self.assertEqual(
                session.turns.active_for_conversation(historical.conversation_id), fresh
            )
            self.assertEqual(
                session.turns.get_session(historical.conversation_id).active_turn_id, fresh.turn_id
            )
            self.assertEqual(
                session.personal_turns.list_for_conversation(
                    conversation_id=historical.conversation_id, limit=10, **self.args()
                ),
                (historical, fresh),
            )

    def test_native_guard_prevents_historical_mutation_and_cohort_relabeling(self):
        historical = self.restore_turn()
        fresh = self.new_turn(historical.conversation_id)
        with closing(connect_existing_database(database_path(self.home))) as connection:
            for statement, values in (
                (
                    "UPDATE conversation_agent_turns SET revision = revision + 1 WHERE turn_id = ?",
                    (historical.turn_id,),
                ),
                (
                    "UPDATE conversation_agent_turns SET history_transition_id = NULL WHERE turn_id = ?",
                    (fresh.turn_id,),
                ),
            ):
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(statement, values)
            value = dict(
                connection.execute(
                    "SELECT * FROM conversation_agent_turns WHERE turn_id = ?",
                    (historical.turn_id,),
                ).fetchone()
            )
            value["history_transition_id"] = connection.execute(
                "SELECT history_transition_id FROM conversation_agent_turns WHERE turn_id = ?",
                (fresh.turn_id,),
            ).fetchone()[0]
            value["accepted_event_sequence"] = 2**62
            connection.execute(
                "DELETE FROM conversation_agent_turns WHERE turn_id = ?", (historical.turn_id,)
            )
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "INSERT INTO conversation_agent_turns ("
                    + ",".join(value)
                    + ") VALUES ("
                    + ",".join("?" for _ in value)
                    + ")",
                    tuple(value.values()),
                )
            connection.rollback()

    def test_second_restore_keeps_each_prior_history_inert(self):
        original = self.restore_turn()
        intermediate = self.new_turn(original.conversation_id)
        self.directory = self.root / "second-archive"
        self.create()
        record = restore.prepare_personal_restore(
            home=self.home,
            backup_directory=self.directory,
            safety_directory=self.root / "second-safety",
            clock=lambda: 1792340001,
        )
        self.apply(record)
        self.storage = select_core_storage(self.home).conversation_storage()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.personal_turns.next_queued(**self.args()))
            for historical in (original, intermediate):
                self.assertEqual(
                    session.personal_turns.get(historical.turn_id, **self.args()), historical
                )
        fresh = self.new_turn(original.conversation_id)
        self.claim(fresh)
        with self.assertRaises(AgentSessionTurnValidationError):
            self.claim(intermediate)

    def test_missing_historical_projection_cannot_be_silently_omitted(self):
        historical = self.restore_turn()
        with closing(connect_existing_database(database_path(self.home))) as connection:
            connection.execute(
                "DELETE FROM conversation_agent_turns WHERE turn_id = ?", (historical.turn_id,)
            )
            connection.commit()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            with self.assertRaises(AgentSessionTurnValidationError):
                session.personal_turns.next_queued(**self.args())
            with self.assertRaises(AgentSessionTurnValidationError):
                session.personal_turns.get(historical.turn_id, **self.args())
