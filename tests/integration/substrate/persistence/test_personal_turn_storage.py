"""The same personal custody fence on two real native selected sessions."""

import tempfile
import unittest
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.app.services.agents.sessions.lifecycle.session_mutations import create_session
from branespace.app.services.agents.sessions.lifecycle.submission import (
    claim_turn_in_current_transaction,
)
from branespace.app.services.agents.sessions.personal.storage import PersonalTurnAccess
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.kernel.domain.agents.sessions.session_run_limits import accepted_turn_event_payload
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE as PROFILE,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_EXECUTION_PROFILE as DIRECT,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
    turn_event_payload,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.branes.service import BraneRegistryService
from tests.integration.substrate.restore.native import fixture as restore_fixture

STAMP = "2026-10-06T12:00:00.000Z"
LATER = "2026-10-06T12:00:01.000Z"


class PersonalTurnContract:
    def initialize(self):
        with self.storage.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
            self.principal = require_personal_scope(session)

    def args(self, scope=None):
        return dict(principal_scope=self.principal, allowed_profiles=(PROFILE,), scope=scope)

    def create(
        self,
        profile=PROFILE,
        *,
        origin="local.http",
        actor="local.node.operator",
        claim_generation=None,
    ):
        conversation = create_session(
            app_home=self.home,
            storage_provider=self.storage,
            clock=lambda: datetime(2026, 10, 6, 12, tzinfo=UTC),
            authority_scope="personal-native-proof",
            idempotency_key=str(uuid4()),
            actor_id="local.node.operator",
            origin="local.http",
        ).session.session_id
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
            message = graph.create_brane_in_current_transaction(
                scope=scope, brane_type="core.message", actor_id="local.node.operator"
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
            payload = dict(
                turn_id=turn.id,
                conversation_id=conversation,
                submitted_message_id=message.id,
                submitted_content_object_id="a" * 64,
                execution_profile=profile,
                command_origin=origin,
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
            accepted = session.events.append(
                event_type="kernel.conversation.turn.accepted",
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                actor_id=actor,
                payload=accepted_turn_event_payload(payload),
            )
            record = AgentSessionTurnRecord(
                turn_id=turn.id,
                conversation_id=conversation,
                submitted_message_id=message.id,
                submitted_content_object_id="a" * 64,
                selection=selection,
                state="queued",
                revision=1,
                command_origin=origin,
                accepted_event_id=accepted.id,
                accepted_event_sequence=accepted.sequence,
                latest_event_id=accepted.id,
                latest_event_sequence=accepted.sequence,
                reason_code="accepted",
                reason="Accepted.",
                created_at=STAMP,
                updated_at=STAMP,
                execution_profile=profile,
            )
            if profile == PROFILE and origin == "local.http":
                return session.personal_turns.insert_queued(record, **self.args(scope))
            record = session.turns.insert_queued(record)
            if claim_generation is not None:
                record = claim_turn_in_current_transaction(
                    turns=session.turns,
                    events=session.events,
                    record=record,
                    generation_id=claim_generation,
                    timestamp=LATER,
                    actor_id=actor,
                )
            return record

    def claim(self, turn):
        with self.storage.session() as session, session.transaction() as scope:
            access = PersonalTurnAccess(session.personal_turns, self.principal, (PROFILE,), scope)
            return claim_turn_in_current_transaction(
                turns=access,
                events=session.events,
                record=turn,
                generation_id=str(uuid4()),
                timestamp=LATER,
            )

    def test_claim_restart_recovery_and_history_use_exact_canonical_facts(self):
        first, still_queued = self.create(), self.create()
        with self.storage.session() as session, session.transaction() as scope:
            self.assertEqual(
                session.personal_turns.queued_for_claim(**self.args(scope)), (first, True)
            )
        running = self.claim(first)
        with self.storage.session() as session, session.transaction() as scope:
            self.assertEqual(
                session.personal_turns.queued_for_claim(**self.args(scope)), (still_queued, False)
            )
            self.assertEqual(
                session.personal_turns.list_running(limit=100, **self.args(scope)), (running,)
            )
            self.assertEqual(session.personal_turns.next_queued(**self.args(scope)), still_queued)
            event = session.events.append(
                event_type="kernel.conversation.turn.outcome_unknown",
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=turn_event_payload(
                    dict(
                        turn_id=running.turn_id,
                        conversation_id=running.conversation_id,
                        previous_revision=running.revision,
                        previous_generation_id=running.claimed_generation_id,
                        reason_code="process_generation_lost",
                    )
                ),
            )
            unknown = session.personal_turns.mark_terminal(
                **self.args(scope),
                turn_id=running.turn_id,
                expected_revision=running.revision,
                state=AgentSessionTurnState.OUTCOME_UNKNOWN,
                expected_state=running.state,
                event_id=event.id,
                event_sequence=event.sequence,
                reason_code="process_generation_lost",
                reason="Execution outcome is unknown.",
                timestamp=LATER,
                agent_run_invocation_id=None,
                job_id=None,
                run_id=None,
                move_id=None,
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.personal_turns.get(first.turn_id, **self.args()), unknown)
            self.assertEqual(session.personal_turns.list_running(limit=100, **self.args()), ())
            self.assertEqual(session.personal_turns.next_queued(**self.args()), still_queued)
            self.assertEqual(
                session.personal_turns.history_before(
                    conversation_id=first.conversation_id,
                    before_sequence=None,
                    limit=10,
                    **self.args(),
                ),
                (),
            )

    def test_foreign_principal_and_stale_scope_never_claim(self):
        turn = self.create()
        with self.storage.session() as session:
            with session.transaction() as scope:
                wrong = PrincipalScope(str(uuid4()), str(uuid4()))
                with self.assertRaises(AgentSessionTurnValidationError):
                    session.personal_turns.next_queued(
                        principal_scope=wrong, allowed_profiles=(PROFILE,), scope=scope
                    )
            with self.assertRaises(TransactionScopeError):
                session.personal_turns.get(turn.turn_id, **self.args(scope))

    def test_supported_work_is_not_hidden_by_an_earlier_other_profile(self):
        other, supported = self.create(DIRECT), self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.personal_turns.next_queued(**self.args()), supported)
            self.assertEqual(
                session.personal_turns.active_for_conversation(
                    other.conversation_id, **self.args()
                ),
                other,
            )
            with self.assertRaises(AgentSessionTurnValidationError):
                session.personal_turns.get(other.turn_id, **self.args())

    def test_active_conversation_checks_only_its_canonical_candidate_set(self):
        first, selected, last = (self.create() for _ in range(3))
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            turns = session.personal_turns
            with patch.object(turns, "_read", wraps=turns._read) as read:
                self.assertEqual(
                    turns.active_for_conversation(selected.conversation_id, **self.args()),
                    selected,
                )
            self.assertEqual([call.args[0] for call in read.call_args_list], [selected.turn_id])
            # Global worker selection must still inspect every candidate.
            with patch.object(turns, "_read", wraps=turns._read) as read:
                self.assertEqual(turns.next_queued(**self.args()), first)
            self.assertEqual(
                {call.args[0] for call in read.call_args_list},
                {first.turn_id, selected.turn_id, last.turn_id},
            )

    def test_corruption_in_excluded_profile_is_not_hidden(self):
        other, _ = self.create(DIRECT), self.create()
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE conversation_agent_turns SET model_id = "
                + self.placeholder
                + " WHERE turn_id = "
                + self.placeholder,
                ("changed-model", other.turn_id),
            )
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(AgentSessionTurnValidationError),
        ):
            session.personal_turns.next_queued(**self.args())

    def test_missing_projection_and_forged_inactive_projection_fail_closed(self):
        turn = self.create()
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "DELETE FROM conversation_agent_turns WHERE turn_id = " + self.placeholder,
                (turn.turn_id,),
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            with self.assertRaises(AgentSessionTurnValidationError):
                session.personal_turns.next_queued(**self.args())
            with self.assertRaises(AgentSessionTurnValidationError):
                session.personal_turns.get(turn.turn_id, **self.args())
            with self.assertRaises(AgentSessionTurnValidationError):
                session.personal_turns.active_for_conversation(turn.conversation_id, **self.args())
            self.assertIsNone(session.personal_turns.get(str(uuid4()), **self.args()))

    def assert_terminal_omission_rejected(
        self,
        *,
        event_type="cancelled",
        source=AGENT_SESSION_TURN_EVENT_SOURCE,
        actor="local.node.operator",
        previous_revision=1,
        keep_terminal_projection=False,
        move_conversation=False,
    ):
        turn = self.create()
        with self.storage.session() as session, session.transaction():
            if keep_terminal_projection:
                session._connection.execute(
                    "UPDATE conversation_agent_turns SET state = 'cancelled', terminal_at = "
                    + self.placeholder
                    + " WHERE turn_id = "
                    + self.placeholder,
                    (LATER, turn.turn_id),
                )
            else:
                session._connection.execute(
                    "DELETE FROM conversation_agent_turns WHERE turn_id = " + self.placeholder,
                    (turn.turn_id,),
                )
            session.events.append(
                event_type="kernel.conversation.turn." + event_type,
                source=source,
                actor_id=actor,
                payload=turn_event_payload(
                    {
                        "turn_id": turn.turn_id,
                        "conversation_id": str(uuid4())
                        if move_conversation
                        else turn.conversation_id,
                        "previous_revision": previous_revision,
                        "reason_code": "operator_cancelled",
                    }
                ),
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            for read in (
                lambda: session.personal_turns.next_queued(**self.args()),
                lambda: session.personal_turns.list_running(limit=100, **self.args()),
                lambda: session.personal_turns.active_for_conversation(
                    turn.conversation_id, **self.args()
                ),
            ):
                with self.assertRaises(AgentSessionTurnValidationError):
                    read()

    def test_wrong_source_terminal_cannot_hide_missing_active_projection(self):
        self.assert_terminal_omission_rejected(source="invalid.test.source")

    def test_wrong_actor_terminal_cannot_hide_missing_active_projection(self):
        self.assert_terminal_omission_rejected(actor="invalid.test.actor")

    def test_invalid_transition_cannot_hide_missing_active_projection(self):
        self.assert_terminal_omission_rejected(event_type="failed")

    def test_wrong_revision_terminal_cannot_hide_missing_active_projection(self):
        self.assert_terminal_omission_rejected(previous_revision=2)

    def test_wrong_source_terminal_cannot_hide_terminal_projection(self):
        self.assert_terminal_omission_rejected(
            source="invalid.test.source", keep_terminal_projection=True
        )

    def test_wrong_actor_terminal_cannot_hide_terminal_projection(self):
        self.assert_terminal_omission_rejected(
            actor="invalid.test.actor", keep_terminal_projection=True
        )

    def test_invalid_transition_cannot_hide_terminal_projection(self):
        self.assert_terminal_omission_rejected(event_type="failed", keep_terminal_projection=True)

    def test_wrong_revision_terminal_cannot_hide_terminal_projection(self):
        self.assert_terminal_omission_rejected(previous_revision=2, keep_terminal_projection=True)

    def test_moved_terminal_conversation_cannot_hide_original_work(self):
        self.assert_terminal_omission_rejected(
            move_conversation=True, keep_terminal_projection=True
        )

    def test_missing_terminal_pages_preserve_live_order_and_validate_late_damage(self):
        first, running, later = self.create(), self.claim(self.create()), self.create()
        with self.storage.session() as session, session.transaction():
            template = dict(session.events.get_event(first.accepted_event_id).payload)
            for number in range(101):
                turn_id = f"00000000-0000-4000-8000-{number:012x}"
                session.events.append(
                    event_type="kernel.conversation.turn.accepted",
                    source=AGENT_SESSION_TURN_EVENT_SOURCE,
                    actor_id="local.node.operator",
                    payload=template | {"turn_id": turn_id, "submitted_message_id": str(uuid4())},
                )
                session.events.append(
                    event_type="kernel.conversation.turn.cancelled",
                    source=AGENT_SESSION_TURN_EVENT_SOURCE,
                    actor_id="local.node.operator",
                    payload=turn_event_payload(
                        {
                            "turn_id": turn_id,
                            "conversation_id": first.conversation_id,
                            "previous_revision": 1,
                            "reason_code": "operator_cancelled",
                        }
                    ),
                )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.personal_turns.next_queued(**self.args()), first)
            self.assertEqual(
                session.personal_turns.list_running(limit=1, **self.args()), (running,)
            )
            self.assertEqual(
                session.personal_turns.active_for_conversation(
                    later.conversation_id, **self.args()
                ),
                later,
            )
        with self.storage.session() as session, session.transaction():
            turn_id = "ffffffff-ffff-4fff-8fff-ffffffffffff"
            session.events.append(
                event_type="kernel.conversation.turn.accepted",
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=template | {"turn_id": turn_id, "submitted_message_id": str(uuid4())},
            )
            session.events.append(
                event_type="kernel.conversation.turn.cancelled",
                source="invalid.test.source",
                actor_id="local.node.operator",
                payload=turn_event_payload(
                    {
                        "turn_id": turn_id,
                        "conversation_id": first.conversation_id,
                        "previous_revision": 1,
                        "reason_code": "operator_cancelled",
                    }
                ),
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            for read in (
                lambda: session.personal_turns.next_queued(**self.args()),
                lambda: session.personal_turns.list_running(limit=1, **self.args()),
                lambda: session.personal_turns.active_for_conversation(
                    first.conversation_id, **self.args()
                ),
            ):
                with self.assertRaises(AgentSessionTurnValidationError):
                    read()
            self.assertEqual(
                session.personal_turns.active_for_conversation(
                    later.conversation_id, **self.args()
                ),
                later,
            )

    def test_missing_terminal_ninth_fact_is_not_ignored(self):
        turn = self.create()
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "DELETE FROM conversation_agent_turns WHERE turn_id = " + self.placeholder,
                (turn.turn_id,),
            )
            for revision in range(1, 9):
                session.events.append(
                    event_type="kernel.conversation.turn.cancelled",
                    source=AGENT_SESSION_TURN_EVENT_SOURCE,
                    actor_id="local.node.operator",
                    payload=turn_event_payload(
                        {
                            "turn_id": turn.turn_id,
                            "conversation_id": turn.conversation_id,
                            "previous_revision": revision,
                            "reason_code": "operator_cancelled",
                        }
                    ),
                )
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(AgentSessionTurnValidationError),
        ):
            session.personal_turns.next_queued(**self.args())

    def test_candidate_cursor_closes_on_early_exit_and_materialization_failure(self):
        turn = self.create()
        cursors = []
        with self.storage.session() as session, session.transaction() as scope:
            store = session.personal_turns
            materialize = store._candidate_records

            def capture(cursor, principal, current):
                cursors.append(cursor)
                return materialize(cursor, principal, current)

            with (
                store._snapshot(self.principal, (PROFILE,), scope) as current,
                patch.object(store, "_candidate_records", side_effect=capture),
            ):
                with store._active_candidates(self.principal, current) as records:
                    self.assertEqual(next(records), turn)
                with self.assertRaises(StopIteration):
                    next(records)
                with (
                    patch.object(
                        store, "_read", side_effect=RuntimeError("materialization failed")
                    ),
                    self.assertRaisesRegex(RuntimeError, "materialization failed"),
                ):
                    store.next_queued(**self.args(scope))
            for cursor in cursors:
                if self.placeholder == "%s":
                    self.assertTrue(cursor.closed)
                else:
                    with self.assertRaises(TransactionScopeError):
                        cursor.fetchone()
        self.assertEqual(len(cursors), 2)
        with self.assertRaises(StopIteration):
            next(records)

    def test_forged_running_generation_is_not_recovered(self):
        running = self.claim(self.create())
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE conversation_agent_turns SET claimed_generation_id = "
                + self.placeholder
                + " WHERE turn_id = "
                + self.placeholder,
                (str(uuid4()), running.turn_id),
            )
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(AgentSessionTurnValidationError),
        ):
            session.personal_turns.list_running(limit=100, **self.args())

    def test_inactive_projection_cannot_hide_canonical_queued_work(self):
        turn = self.create()
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE conversation_agent_turns SET state = 'cancelled', terminal_at = "
                + self.placeholder
                + " WHERE turn_id = "
                + self.placeholder,
                (LATER, turn.turn_id),
            )
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(AgentSessionTurnValidationError),
        ):
            session.personal_turns.next_queued(**self.args())

    def test_malformed_active_identity_cannot_disappear_before_profile_filtering(self):
        turn = self.create()
        with self.storage.session() as session, session.transaction():
            session.events.append(
                event_type="kernel.conversation.turn.dispatch_started",
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload={
                    "turn_id": "",
                    "conversation_id": turn.conversation_id,
                    "schema_version": 1,
                },
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            with self.assertRaises(AgentSessionTurnValidationError):
                session.personal_turns.next_queued(**self.args())
            with self.assertRaises(AgentSessionTurnValidationError):
                session.personal_turns.active_for_conversation(turn.conversation_id, **self.args())

    def test_bad_dispatch_generation_rolls_back_the_actual_claim(self):
        turn = self.create()
        with (
            self.assertRaises(AgentSessionTurnValidationError),
            self.storage.session() as session,
            session.transaction() as scope,
        ):
            event = session.events.append(
                event_type="kernel.conversation.turn.dispatch_started",
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=turn_event_payload(
                    {
                        "turn_id": turn.turn_id,
                        "conversation_id": turn.conversation_id,
                        "previous_revision": 1,
                        "generation_id": str(uuid4()),
                    }
                ),
            )
            session.personal_turns.mark_running(
                **self.args(scope),
                turn_id=turn.turn_id,
                expected_revision=1,
                generation_id=str(uuid4()),
                event_id=event.id,
                event_sequence=event.sequence,
                timestamp=LATER,
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.personal_turns.get(turn.turn_id, **self.args()), turn)

    def test_cancelled_history_and_missing_inventory_projection(self):
        turn = self.create()
        with self.storage.session() as session, session.transaction() as scope:
            event = session.events.append(
                event_type="kernel.conversation.turn.cancelled",
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=turn_event_payload(
                    {
                        "turn_id": turn.turn_id,
                        "conversation_id": turn.conversation_id,
                        "previous_revision": 1,
                        "reason_code": "operator_cancelled",
                        "dispatched": False,
                    }
                ),
            )
            cancelled = session.personal_turns.mark_cancelled(
                **self.args(scope),
                turn_id=turn.turn_id,
                expected_revision=1,
                expected_state=turn.state,
                event_id=event.id,
                event_sequence=event.sequence,
                timestamp=LATER,
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.personal_turns.history_before(
                    conversation_id=turn.conversation_id,
                    before_sequence=None,
                    limit=10,
                    **self.args(),
                ),
                (cancelled,),
            )
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "DELETE FROM conversation_agent_turns WHERE turn_id = " + self.placeholder,
                (turn.turn_id,),
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.personal_turns.next_queued(**self.args()))
            self.assertEqual(session.personal_turns.list_running(limit=100, **self.args()), ())
            self.assertIsNone(
                session.personal_turns.active_for_conversation(turn.conversation_id, **self.args())
            )
            with self.assertRaises(AgentSessionTurnValidationError):
                session.personal_turns.history_before(
                    conversation_id=turn.conversation_id,
                    before_sequence=None,
                    limit=10,
                    **self.args(),
                )
            with self.assertRaises(AgentSessionTurnValidationError):
                session.personal_turns.list_for_conversation(
                    conversation_id=turn.conversation_id, limit=10, **self.args()
                )

    def test_actual_managed_admission_is_validated_then_excluded_from_personal_custody(self):
        from tests.integration.agents.runs.lifecycle.test_managed_turn_admission import (
            ManagedTurnAdmissionContract,
        )

        owner = self

        class ManagedFixture(unittest.TestCase):
            setUp = ManagedTurnAdmissionContract.setUp
            accept = ManagedTurnAdmissionContract.accept

            def prepare_storage(self):
                self.provider = owner.storage
                if owner.placeholder == "%s":
                    self.namespace = owner.namespace
                else:
                    from branespace.data_layer.sqlite.runtime.namespace import (
                        SQLiteManagedNamespace,
                    )

                    selected = select_core_storage(owner.home)
                    self.namespace = SQLiteManagedNamespace(
                        selected.conversation_storage().path,
                        expected_store_id=selected.binding.identity.store_id,
                    )
                    self.namespace.provision()

        fixture = ManagedFixture()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        managed = fixture.accept().turn
        local = self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.personal_turns.next_queued(**self.args()), local)
            self.assertEqual(session.personal_turns.list_running(limit=100, **self.args()), ())
            with self.assertRaises(AgentSessionTurnValidationError):
                session.personal_turns.get(managed.turn_id, **self.args())
        with self.storage.session() as session, session.transaction() as scope:
            self.assertEqual(
                session.personal_turns.list_interrupted_remote_turns(limit=100, **self.args(scope)),
                (),
            )
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE conversation_agent_turns SET model_id = "
                + self.placeholder
                + " WHERE turn_id = "
                + self.placeholder,
                ("forged-managed-selection", managed.turn_id),
            )
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(AgentSessionTurnValidationError),
        ):
            session.personal_turns.next_queued(**self.args())
        with (
            self.storage.session() as session,
            session.transaction() as scope,
            self.assertRaises(AgentSessionTurnValidationError),
        ):
            session.personal_turns.list_interrupted_remote_turns(limit=100, **self.args(scope))

    def test_zero_after_cursor_includes_first_canonical_turn(self):
        turn = self.create()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.personal_turns.list_for_conversation(
                    conversation_id=turn.conversation_id,
                    after_sequence=0,
                    limit=1,
                    **self.args(),
                ),
                (turn,),
            )

    def _cancel_for_history(self, turn):
        with self.storage.session() as session, session.transaction() as scope:
            event = session.events.append(
                event_type="kernel.conversation.turn.cancelled",
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=turn_event_payload(
                    {
                        "turn_id": turn.turn_id,
                        "conversation_id": turn.conversation_id,
                        "previous_revision": 1,
                        "reason_code": "operator_cancelled",
                        "dispatched": False,
                    }
                ),
            )
            return session.personal_turns.mark_cancelled(
                **self.args(scope),
                turn_id=turn.turn_id,
                expected_revision=1,
                expected_state=turn.state,
                event_id=event.id,
                event_sequence=event.sequence,
                timestamp=LATER,
            )

    def test_newest_projection_cannot_demote_canonical_history_below_window(self):
        older = self._cancel_for_history(self.create())
        reuse = SimpleNamespace(session=SimpleNamespace(session_id=older.conversation_id))
        with patch(__name__ + ".create_session", return_value=reuse):
            newest = self._cancel_for_history(self.create())

        def corrupt():
            with self.storage.session() as session, session.transaction():
                session._connection.execute(
                    "UPDATE conversation_agent_turns SET accepted_event_sequence = 1 WHERE turn_id = "
                    + self.placeholder,
                    (newest.turn_id,),
                )

        if self.placeholder == "%s":
            # PostgreSQL already rejects the incoherent projected sequence at
            # its native cohort trigger. Never disable that protection to test a query.
            with self.assertRaises(ConversationStorageError):
                corrupt()
            with self.storage.session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(
                    session.personal_turns.history_before(
                        conversation_id=older.conversation_id,
                        before_sequence=None,
                        limit=1,
                        **self.args(),
                    ),
                    (newest,),
                )
        else:
            corrupt()
            with (
                self.storage.session(readonly=True) as session,
                session.read_snapshot(),
                self.assertRaises(AgentSessionTurnValidationError),
            ):
                session.personal_turns.history_before(
                    conversation_id=older.conversation_id,
                    before_sequence=None,
                    limit=1,
                    **self.args(),
                )

    def test_other_session_participant_is_not_accepted(self):
        # Reject the foreign participant and require the poisoned lease to fail cleanup.
        with (
            self.assertRaises(TransactionScopeError),
            self.storage.session() as first,
            self.storage.session() as other,
        ):
            first.personal_turns._identities = other.local_identity
            with self.assertRaises(TransactionScopeError):
                first.personal_turns.next_queued(**self.args())
        with self.storage.session() as fresh:
            self.assertIsNone(fresh.personal_turns.next_queued(**self.args()))

    def test_remote_restart_evidence_preserves_retained_actor_without_new_claim(self):
        from branespace.kernel.domain.tools.agent.authority.scopes import FUNCTION_TOOLS_PROFILE

        remote = self.create(
            FUNCTION_TOOLS_PROFILE,
            origin="remote.channel",
            actor="remote.channel:" + "a" * 64,
            claim_generation=str(uuid4()),
        )
        local = self.create()
        with self.storage.session() as session, session.transaction() as scope:
            self.assertEqual(
                session.personal_turns.list_interrupted_remote_turns(
                    principal_scope=self.principal,
                    allowed_profiles=(FUNCTION_TOOLS_PROFILE,),
                    limit=100,
                    scope=scope,
                ),
                (remote,),
            )
            self.assertEqual(session.personal_turns.next_queued(**self.args()), local)
            self.assertEqual(session.personal_turns.list_running(limit=100, **self.args()), ())

    def test_remote_recovery_requires_private_principal_and_active_writer_scope(self):
        from branespace.kernel.domain.tools.agent.authority.scopes import FUNCTION_TOOLS_PROFILE

        remote = self.create(
            FUNCTION_TOOLS_PROFILE,
            origin="remote.channel",
            actor="remote.channel:" + "a" * 64,
            claim_generation=str(uuid4()),
        )
        with self.storage.session() as session:
            with session.transaction() as scope:
                arguments = dict(
                    principal_scope=self.principal,
                    allowed_profiles=(FUNCTION_TOOLS_PROFILE,),
                    limit=100,
                    scope=scope,
                )
                wrong = PrincipalScope(str(uuid4()), self.principal.private_space_id)
                with self.assertRaises(AgentSessionTurnValidationError):
                    session.personal_turns.list_interrupted_remote_turns(
                        **{**arguments, "principal_scope": wrong}
                    )
                self.assertEqual(
                    session.personal_turns.list_interrupted_remote_turns(**arguments), (remote,)
                )
            with self.assertRaises(TransactionScopeError):
                session.personal_turns.list_interrupted_remote_turns(**arguments)

    def test_remote_recovery_is_bounded_ordered_and_rejects_missing_projection(self):
        from branespace.kernel.domain.tools.agent.authority.scopes import FUNCTION_TOOLS_PROFILE

        first, second = (
            self.create(
                FUNCTION_TOOLS_PROFILE,
                origin="remote.channel",
                actor="remote.channel:" + "a" * 64,
                claim_generation=str(uuid4()),
            )
            for _ in range(2)
        )
        with self.storage.session() as session, session.transaction() as scope:
            arguments = dict(
                principal_scope=self.principal,
                allowed_profiles=(FUNCTION_TOOLS_PROFILE,),
                limit=1,
                scope=scope,
            )
            self.assertEqual(
                session.personal_turns.list_interrupted_remote_turns(**arguments), (first,)
            )
            session._connection.execute(
                "DELETE FROM conversation_agent_turns WHERE turn_id = " + self.placeholder,
                (second.turn_id,),
            )
            with self.assertRaises(AgentSessionTurnValidationError):
                session.personal_turns.list_interrupted_remote_turns(**arguments)


class SQLitePersonalTurnTests(PersonalTurnContract, unittest.TestCase):
    placeholder = "?"

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.storage = select_core_storage(self.home).conversation_storage()
        self.initialize()

    def test_worker_entry_continues_past_its_first_page_and_expires_at_mutation(self):
        from branespace.app.services.agents.sessions.personal.storage import (
            PersonalExecutionStorage,
            personal_turn_session,
        )
        from branespace.data_layer.agent_custody.turns.candidates import changed_worker_candidates
        from branespace.data_layer.agent_custody.turns.worker_visit import admitted_worker_rows

        self.addCleanup(self.storage.connection_owner.close)
        self._cancel_for_history(self.create())
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
            self.assertIsNone(session.personal_turns.next_queued(**self.args()))
        expected = {self.create().turn_id for _ in range(6)}
        execution = PersonalExecutionStorage(self.storage, expected_history=history)
        with personal_turn_session(execution, worker_read=True) as current:
            personal = current.session.personal_turns
            frontier, prior, page = admitted_worker_rows(personal)
            self.assertIsNotNone(frontier)
            self.assertEqual(len({row["selected_turn_id"] for row in page}), 4)
            records = changed_worker_candidates(
                personal, self.principal, history, prior, dialect="sqlite"
            )
            self.assertEqual({record.turn_id for record in records}, expected)
            current.session.events.append_in_current_transaction(
                scope=current.scope,
                event_type="worker.test_change",
                source="test",
                actor_id=None,
                payload={},
            )
            self.assertIsNone(admitted_worker_rows(personal))

    def test_availability_uses_open_canonical_heads_and_cannot_hide_active_work(self):
        self.assertFalse(self.storage.queued_turn_work_available())
        before = self.storage.local_changes.sequence
        turn = self.create()
        self.assertGreater(self.storage.local_changes.sequence, before)
        self.assertTrue(self.storage.queued_turn_work_available())
        closed = self._cancel_for_history(turn)
        self.assertFalse(self.storage.queued_turn_work_available())
        with self.storage.session() as session, session.transaction():
            session.events.append(
                event_type="kernel.conversation.turn.cancelled",
                source="invalid.source",
                actor_id="local.node.operator",
                payload=turn_event_payload(
                    {
                        "turn_id": closed.turn_id,
                        "conversation_id": closed.conversation_id,
                        "previous_revision": 2,
                        "reason_code": "operator_cancelled",
                    }
                ),
            )
        self.assertTrue(self.storage.queued_turn_work_available())


class PostgreSQLPersonalTurnTests(PersonalTurnContract, restore_fixture.PostgreSQLRestoreFixture):
    placeholder = "%s"

    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "unselected-home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            initial = session.history.current()
        self.storage = self.provider(initial)
        self.initialize()


class PostgreSQLMigrationResourceTests(unittest.TestCase):
    def test_baseline_resources_have_unique_contiguous_identities(self):
        from branespace.data_layer.postgresql.database.migrations import load_migrations

        migrations = load_migrations()
        self.assertGreaterEqual(len(migrations), 7)
        self.assertEqual(
            [item.version for item in migrations],
            [f"{value:04d}" for value in range(1, len(migrations) + 1)],
        )

    def test_misplaced_missing_nested_or_duplicate_resources_fail_closed(self):
        from branespace.data_layer.postgresql.database import migrations

        for fault in ("root", "unknown", "nested", "missing", "duplicate"):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / "baseline").mkdir()
                (root / "baseline/0001_example.sql").write_text("SELECT 1;")
                if fault == "missing":
                    (root / "baseline/0001_example.sql").unlink()
                    (root / "baseline").rmdir()
                else:
                    target = (
                        root
                        / {
                            "root": "9999_wrong.sql",
                            "unknown": "other/9999_wrong.sql",
                            "nested": "baseline/nested/9999_wrong.sql",
                            "duplicate": "baseline/0001_duplicate.sql",
                        }[fault]
                    )
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text("SELECT 1;")
                with (
                    patch.object(migrations.resources, "files", return_value=root),
                    self.assertRaises(ConversationStorageError) as caught,
                ):
                    migrations.load_migrations()
                self.assertNotIn(temporary, str(caught.exception))
                self.assertNotIn("wrong.sql", str(caught.exception))
