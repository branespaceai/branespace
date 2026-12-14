"""Exact personal attachment custody on native SQLite and PostgreSQL sessions."""

import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.conversations.messages.content import PreparedMessageContent
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.app.services.agents.sessions.lifecycle.session_mutations import create_session
from branespace.app.services.agents.sessions.personal.acceptance import record_queued_turn
from branespace.app.services.agents.sessions.personal.storage import PersonalTurnAccess
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
    AgentSessionTurnAttachment,
    AgentSessionTurnSelection,
    AgentSessionTurnValidationError,
    turn_event_payload,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE as CONTEXTUAL,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE as TEXT,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.message_content import message_content_bytes_from_text
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.substrate.restore.native import fixture as restore_fixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.oracle_turns import prepare_turns

STAMP = "2026-10-06T12:00:00.000Z"
PROFILES = (TEXT, CONTEXTUAL)


class ContextualTurnContract:
    def initialize(self):
        with self.storage.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
            self.principal = require_personal_scope(session)

    def args(self, scope=None):
        return dict(principal_scope=self.principal, allowed_profiles=PROFILES, scope=scope)

    @staticmethod
    def graph(session):
        return session.brane_commands

    def create_conversation(self):
        return create_session(
            app_home=self.home,
            storage_provider=self.storage,
            clock=lambda: datetime(2026, 10, 6, 12, tzinfo=UTC),
            authority_scope="contextual-native-proof",
            idempotency_key=str(uuid4()),
            actor_id="local.node.operator",
            origin="local.http",
        ).session.session_id

    def create(self, *, conversation=None, attachment=None, intercept=None):
        conversation = self.create_conversation() if conversation is None else conversation
        with self.storage.session() as session, session.transaction() as scope:
            graph = self.graph(session)
            if attachment is None:
                artifact = graph.create_brane_in_current_transaction(
                    scope=scope, brane_type="core.artifact", actor_id="local.node.operator"
                )
                version = graph.create_brane_in_current_transaction(
                    scope=scope, brane_type="core.artifact.version", actor_id="local.node.operator"
                )
                attachment = AgentSessionTurnAttachment(
                    1, artifact.id, version.id, "b" * 64, "private-proof.txt", "text/plain", 23
                )
            selection = AgentSessionTurnSelection(
                "preset_" + "a" * 32,
                "rev_" + "b" * 32,
                "Contextual native proof",
                "example.agent",
                "example.agent",
                "example.model",
                "example.model",
                "synthetic",
            )
            access = self.turn_access(session, scope)
            if intercept is not None:
                access = SimpleNamespace(
                    insert_queued=lambda record, **kwargs: intercept(session, scope, record, kwargs)
                )
            return record_queued_turn(
                registry=graph,
                content_store=session.structured_content,
                transaction_scope=scope,
                events=session.events,
                turns=access,
                session_id=conversation,
                selection=selection,
                conversation_authority_selection=selection,
                stored_input=PreparedMessageContent(
                    message_content_bytes_from_text("context fixture")
                ),
                execution_profile=CONTEXTUAL,
                origin="local.http",
                actor_id="local.node.operator",
                timestamp=STAMP,
                normalized_attachments=(attachment,),
                attachment_egress_confirmed=True,
            )

    def turn_access(self, session, scope):
        return PersonalTurnAccess(session.personal_turns, self.principal, PROFILES, scope)

    def cancel(self, record):
        with self.storage.session() as session, session.transaction() as scope:
            event = session.events.append(
                event_type="kernel.conversation.turn.cancelled",
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=turn_event_payload(
                    dict(
                        turn_id=record.turn_id,
                        conversation_id=record.conversation_id,
                        previous_revision=record.revision,
                        reason_code="operator_cancelled",
                        dispatched=False,
                    )
                ),
            )
            return session.personal_turns.mark_cancelled(
                turn_id=record.turn_id,
                expected_revision=record.revision,
                expected_state=record.state,
                event_id=event.id,
                event_sequence=event.sequence,
                timestamp=STAMP,
                **self.args(scope),
            )

    def test_reopen_all_native_read_paths_and_first_appearance(self):
        first = self.cancel(self.create())
        reused = self.create(conversation=first.conversation_id, attachment=first.attachments[0])
        foreign = self.create(attachment=first.attachments[0])
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            for store in (session.turns, session.personal_turns):
                arguments = self.args() if store is session.personal_turns else {}
                self.assertEqual(store.get(first.turn_id, **arguments), first)
                self.assertEqual(
                    store.list_for_conversation(
                        conversation_id=first.conversation_id, limit=10, **arguments
                    ),
                    (first, reused),
                )
                self.assertEqual(
                    store.history_before(
                        conversation_id=first.conversation_id,
                        before_sequence=reused.accepted_event_sequence,
                        limit=10,
                        **arguments,
                    ),
                    (first,),
                )
            self.assertEqual(session.turns.active_for_conversation(first.conversation_id), reused)
            self.assertEqual(session.turns.latest_for_conversation(first.conversation_id), reused)
            for turn, expected in (
                (first, {first.attachments[0].artifact_version_id}),
                (reused, set()),
                (foreign, {first.attachments[0].artifact_version_id}),
            ):
                self.assertEqual(
                    session.personal_turns.first_appearance_attachment_versions(
                        turn, **self.args()
                    ),
                    frozenset(expected),
                )

    def test_missing_and_changed_projection_rows_fail_before_personal_disclosure(self):
        for mutation in ("missing", "selector", "position"):
            with self.subTest(mutation=mutation):
                turn = self.create()
                with self.storage.session() as session, session.transaction():
                    if mutation == "missing":
                        sql = "DELETE FROM conversation_agent_turn_attachments WHERE turn_id = "
                    elif mutation == "selector":
                        sql = (
                            "UPDATE conversation_agent_turn_attachments "
                            "SET display_name = 'PRIVATE-DIAGNOSTIC-MARKER' WHERE turn_id = "
                        )
                    else:
                        sql = "UPDATE conversation_agent_turn_attachments SET position=2 WHERE turn_id = "
                    session._connection.execute(sql + self.placeholder, (turn.turn_id,))
                with self.storage.session(readonly=True) as session, session.read_snapshot():
                    with self.assertRaises(AgentSessionTurnValidationError) as caught:
                        session.personal_turns.get(turn.turn_id, **self.args())
                    self.assertNotIn("PRIVATE-DIAGNOSTIC-MARKER", str(caught.exception))

    def test_current_record_scope_and_connection_are_required_for_first_appearance(self):
        turn = self.create()
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(AgentSessionTurnValidationError),
        ):
            session.personal_turns.first_appearance_attachment_versions(
                replace(turn, reason="stale projection"), **self.args()
            )
        with self.storage.session() as session, self.storage.session(readonly=True) as other:
            session.personal_turns._turns = other.turns
            with self.assertRaises(TransactionScopeError):
                session.personal_turns.first_appearance_attachment_versions(turn, **self.args())

    def test_native_confirmation_constraint_rejects_unconfirmed_rows(self):
        turn = self.create()
        with (
            self.assertRaises(ConversationStorageError),
            self.storage.session() as session,
            session.transaction(),
        ):
            session._connection.execute(
                "UPDATE conversation_agent_turn_attachments SET egress_confirmed=0 "
                "WHERE turn_id=" + self.placeholder,
                (turn.turn_id,),
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.personal_turns.get(turn.turn_id, **self.args()), turn)


class SQLiteContextualTurnTests(ContextualTurnContract, unittest.TestCase):
    placeholder = "?"

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = self.enterContext(select_core_storage(self.home)).conversation_storage()
        self.initialize()


class PostgreSQLContextualTurnTests(
    ContextualTurnContract, restore_fixture.PostgreSQLRestoreFixture
):
    placeholder = "%s"

    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "unselected-home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.storage = self.provider(history)
        self.initialize()

    def test_ordered_relation_and_canonical_event_are_required(self):
        for mutation in ("role", "source", "weight", "order"):
            with self.subTest(mutation=mutation):
                turn = self.create()
                with self.storage.session() as session, session.transaction():
                    relation_id = session._connection.execute(
                        "SELECT relation_id FROM conversation_agent_turn_attachments WHERE turn_id=%s",
                        (turn.turn_id,),
                    ).fetchone()["relation_id"]
                    if mutation == "role":
                        session._connection.execute(
                            "UPDATE relation_participants SET role='changed' WHERE relation_id=%s AND position=2",
                            (relation_id,),
                        )
                    elif mutation == "source":
                        session._connection.execute(
                            "UPDATE relations SET source_event_id=%s WHERE id=%s",
                            (turn.accepted_event_id, relation_id),
                        )
                    elif mutation == "weight":
                        session._connection.execute(
                            "UPDATE relations SET weight=2 WHERE id=%s", (relation_id,)
                        )
                    else:
                        for old, new in ((1, 3), (2, 1), (3, 2)):
                            session._connection.execute(
                                "UPDATE relation_participants SET position=%s WHERE relation_id=%s AND position=%s",
                                (new, relation_id, old),
                            )
                with (
                    self.storage.session(readonly=True) as session,
                    session.read_snapshot(),
                    self.assertRaises(AgentSessionTurnValidationError),
                ):
                    session.turns.get(turn.turn_id)

    def test_extra_input_relation_without_a_sealed_selector_is_rejected(self):
        turn = self.create()
        with self.storage.session() as session, session.transaction() as scope:
            graph = self.graph(session)
            other = graph.create_brane_in_current_transaction(
                scope=scope, brane_type="core.artifact.version", actor_id="local.node.operator"
            )
            graph.create_relation_in_current_transaction(
                scope=scope,
                relation_type=CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
                participants=(
                    RelationParticipant("turn", RelationTargetType.BRANE, turn.turn_id, 1),
                    RelationParticipant("artifact_version", RelationTargetType.BRANE, other.id, 2),
                ),
                actor_id="local.node.operator",
            )
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(AgentSessionTurnValidationError),
        ):
            session.personal_turns.get(turn.turn_id, **self.args())

    def test_wrong_relation_insert_is_rejected_before_projection_write(self):
        def wrong_relation(session, scope, record, kwargs):
            with self.assertRaises(AgentSessionTurnValidationError):
                session.personal_turns.insert_queued(
                    record, attachment_relation_ids=(str(uuid4()),), **self.args(scope)
                )
            self.assertIsNone(
                session._connection.execute(
                    "SELECT 1 FROM conversation_agent_turns WHERE turn_id=%s", (record.turn_id,)
                ).fetchone()
            )
            return record

        self.create(intercept=wrong_relation)

    def test_standalone_profile_and_forged_managed_contextual_insertion_are_rejected(self):
        def invalid_profile(session, scope, record, kwargs):
            for candidate in (
                replace(record, execution_profile=AGENT_SESSION_CONTEXTUAL_EXECUTION_PROFILE),
                replace(record),
            ):
                if candidate.execution_profile == CONTEXTUAL:
                    object.__setattr__(candidate, "command_origin", "managed.http")
                with self.assertRaises(AgentSessionTurnValidationError):
                    session.turns.insert_queued(candidate, **kwargs)
            with self.assertRaises(AgentSessionTurnValidationError):
                session.personal_turns.next_queued(
                    principal_scope=self.principal,
                    allowed_profiles=(AGENT_SESSION_CONTEXTUAL_EXECUTION_PROFILE,),
                    scope=scope,
                )
            return record

        self.create(intercept=invalid_profile)

    def test_wrong_namespace_pin_cannot_read_attachments(self):
        turn = self.create()
        foreign = replace(self.storage, expected_store_id=str(uuid4()))
        with (
            self.assertRaises(ConversationStorageError),
            foreign.session(readonly=True) as session,
            session.read_snapshot(),
        ):
            session.turns.get(turn.turn_id)


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleTurnAttachmentTests(unittest.TestCase):
    """Sealed selectors through the real acceptance writer; no personal-worker admission."""

    graph = staticmethod(ContextualTurnContract.graph)
    create = ContextualTurnContract.create
    create_conversation = ContextualTurnContract.create_conversation

    def setUp(self):
        prepare_turns(self)
        self.storage = self.provider
        ContextualTurnContract.initialize(self)

    def turn_access(self, session, scope):
        session.require_participants(scope)
        return session.turns

    def cancel(self, record):
        with self.storage.session() as session, session.transaction():
            event = session.events.append(
                event_type="kernel.conversation.turn.cancelled",
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=turn_event_payload(
                    {
                        "turn_id": record.turn_id,
                        "conversation_id": record.conversation_id,
                        "previous_revision": record.revision,
                    }
                ),
            )
            return session.turns.mark_cancelled(
                turn_id=record.turn_id,
                expected_revision=record.revision,
                expected_state=record.state,
                event_id=event.id,
                event_sequence=event.sequence,
                timestamp=STAMP,
            )

    def test_acceptance_reopen_history_and_first_appearance(self):
        from branespace.data_layer.oracle.agents.conversations.attachments import (
            first_appearance_attachment_versions,
        )

        first = self.cancel(self.create())
        reused = self.create(conversation=first.conversation_id, attachment=first.attachments[0])
        foreign = self.create(attachment=first.attachments[0])
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.turns.get(first.turn_id), first)
            self.assertEqual(
                session.turns.list_for_conversation(
                    conversation_id=first.conversation_id, limit=10
                ),
                (first, reused),
            )
            self.assertEqual(
                session.turns.history_before(
                    conversation_id=first.conversation_id,
                    before_sequence=reused.accepted_event_sequence,
                    limit=10,
                ),
                (first,),
            )
            self.assertEqual(session.turns.active_for_conversation(first.conversation_id), reused)
            for turn, expected in (
                (first, {first.attachments[0].artifact_version_id}),
                (reused, set()),
                (foreign, {first.attachments[0].artifact_version_id}),
            ):
                self.assertEqual(
                    first_appearance_attachment_versions(session.connection, turn),
                    frozenset(expected),
                )

    def test_missing_changed_and_reordered_selectors_fail_closed(self):
        from branespace.data_layer.oracle.database.statements import execute

        for mutation in (
            "DELETE FROM conversation_agent_turn_attachments",
            "UPDATE conversation_agent_turn_attachments SET display_name='forged'",
            "UPDATE conversation_agent_turn_attachments SET position=2",
        ):
            turn = self.create()
            with self.storage.session() as session, session.transaction():
                execute(
                    session.connection,
                    mutation + " WHERE turn_id=:turn_id",
                    {"turn_id": turn.turn_id},
                )
            with (
                self.storage.session() as session,
                self.assertRaises(AgentSessionTurnValidationError),
            ):
                session.turns.get(turn.turn_id)

    def test_projection_failure_rolls_back_acceptance_graph_and_relations(self):
        from unittest.mock import patch

        conversation = self.create_conversation()
        with self.storage.session() as session:
            before = session.events.head_sequence()
        with (
            patch(
                "branespace.data_layer.oracle.agents.conversations.turns.insert_attachments",
                side_effect=ValueError("injected"),
            ),
            self.assertRaises(ValueError),
        ):
            self.create(conversation=conversation)
        with self.storage.session() as session:
            self.assertEqual(session.events.head_sequence(), before)
            self.assertIsNone(session.turns.latest_for_conversation(conversation))
            self.assertEqual(session.turns.get_session(conversation).turn_count, 0)
