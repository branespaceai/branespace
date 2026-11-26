"""Canonical and projected terminal queue history across selected storage adapters."""

import json
from dataclasses import replace
from uuid import uuid4

from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.app.services.agents.sessions.personal.storage import PersonalExecutionStorage
from branespace.kernel.domain.agents.routing.attempts import (
    ROUTING_ATTEMPT_BRANE,
    ROUTING_ATTEMPT_EVENT,
    ROUTING_ATTEMPT_SOURCE,
    RoutingAttempt,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    INPUT_EVENT,
    INPUT_SOURCE,
    PendingInputConflict,
)


class TerminalQueueHistoryChecks:
    def test_older_malformed_terminal_route_cannot_hide_behind_newer_route(self):
        conversation = self.conversation()
        with self.transaction() as (session, store, _):
            # No route projection is permitted to erase a canonical reservation.
            # A newer unrelated route used to hide this older invalid closure.
            for position in range(2):
                route = RoutingAttempt(
                    str(uuid4()),
                    conversation,
                    "preset_" + "a" * 32,
                    "rev_" + "b" * 32,
                    "sha256:" + str(position) * 64,
                    "sha256:" + "c" * 64,
                    "d" * 64,
                )
                session.events.append(
                    event_type=ROUTING_ATTEMPT_EVENT,
                    source=ROUTING_ATTEMPT_SOURCE,
                    actor_id="local.node.operator",
                    payload=route.payload(),
                )
                session.events.append(
                    event_type=ROUTING_ATTEMPT_EVENT,
                    source="wrong.owner" if position == 0 else ROUTING_ATTEMPT_SOURCE,
                    actor_id="local.node.operator",
                    payload=route.advance(state="cancelled").payload(),
                )
            with self.assertRaises(PendingInputConflict):
                store.active_route(conversation)

    def test_missing_owner_projection_cannot_erase_recovery_or_reuse_previous_authority(self):
        record = self.record()
        with self.transaction() as (session, store, _):
            store.put(record, content=self.input_content)
            self.assertEqual(store.sessions(), (record.session_id,))
            self.assertEqual(store.get(record.input_id), record)
            self.fixture_execute(
                session,
                "DELETE FROM resource_ownerships WHERE resource_id = " + self.placeholder,
                (record.session_id,),
            )
            for read in (store.sessions, lambda: store.get(record.input_id)):
                with self.assertRaises(PendingInputConflict):
                    read()

    def poison_terminal_input(self, *, move=False, completed=False, invalid_interior=False):
        record = self.record()
        other = self.conversation() if move else record.session_id
        with self.transaction() as (session, store, _):
            store.put(record, content=self.input_content)
            if invalid_interior:
                held = record.advance(state="held")
                for intermediate in (held, replace(held, revision=3, state="pending")):
                    session.events.append(
                        event_type=INPUT_EVENT,
                        source=INPUT_SOURCE,
                        actor_id="local.node.operator",
                        payload=intermediate.payload(),
                    )
            changed = replace(
                record,
                revision=4 if invalid_interior else 2,
                state="completed" if completed else "removed",
                session_id=other,
                request_digest=record.request_digest
                if move or completed or invalid_interior
                else "c" * 64,
            )
            event = session.events.append(
                event_type=INPUT_EVENT,
                source=INPUT_SOURCE,
                actor_id="local.node.operator",
                payload=changed.payload(),
            )
            fields = changed.payload()
            self.fixture_execute(
                session,
                "UPDATE conversation_pending_inputs SET "
                + ", ".join(field + " = " + self.placeholder for field in fields)
                + ", latest_event_id = "
                + self.placeholder
                + " WHERE input_id = "
                + self.placeholder,
                (*fields.values(), event.id, record.input_id),
            )
            for read in (
                lambda: store.get(record.input_id),
                lambda: store.list(record.session_id),
                store.sessions,
            ):
                with self.assertRaises(PendingInputConflict):
                    read()

    def test_terminal_input_cannot_change_immutable_identity_and_disappear(self):
        self.poison_terminal_input()

    def test_moved_terminal_input_cannot_disappear_from_its_original_session(self):
        self.poison_terminal_input(move=True)

    def test_pending_input_cannot_become_completed_without_admission(self):
        self.poison_terminal_input(completed=True)

    def test_valid_terminal_head_cannot_hide_an_invalid_intermediate_transition(self):
        self.poison_terminal_input(invalid_interior=True)

    def test_missing_latest_cancelled_turn_cannot_bypass_queue_review(self):
        turn = self._cancel_for_history(self.create())
        record = self.record(turn.conversation_id)
        with self.transaction() as (session, store, _):
            store.put(record, content=self.input_content)
            self.fixture_execute(
                session,
                "DELETE FROM conversation_agent_turns WHERE turn_id = " + self.placeholder,
                (turn.turn_id,),
            )
        pending = PendingInputs(self.home, execution=PersonalExecutionStorage(self.storage))
        with self.assertRaises(PendingInputConflict):
            pending.claim(record.session_id)
        with self.transaction() as (_, store, __):
            self.assertEqual(store.get(record.input_id), record)

    def test_terminal_route_cannot_change_immutable_identity_and_disappear(self):
        conversation = self.conversation()
        route = RoutingAttempt(
            str(uuid4()),
            conversation,
            "preset_" + "a" * 32,
            "rev_" + "b" * 32,
            "sha256:" + "a" * 64,
            "sha256:" + "c" * 64,
            "d" * 64,
        )
        with self.transaction() as (session, store, _):
            first = session.events.append(
                event_type=ROUTING_ATTEMPT_EVENT,
                source=ROUTING_ATTEMPT_SOURCE,
                actor_id="local.node.operator",
                payload=route.payload(),
            )
            session.branes.create_brane(
                brane_id=route.attempt_id,
                brane_type=ROUTING_ATTEMPT_BRANE,
                source_event_id=first.id,
            )
            changed = replace(
                route, revision=2, state="cancelled", request_digest="sha256:" + "b" * 64
            )
            latest = session.events.append(
                event_type=ROUTING_ATTEMPT_EVENT,
                source=ROUTING_ATTEMPT_SOURCE,
                actor_id="local.node.operator",
                payload=changed.payload(),
            )
            fields = dict(
                attempt_id=route.attempt_id,
                conversation_id=conversation,
                request_key_digest=route.request_key_digest,
                state=route.state,
                revision=route.revision,
                turn_id=None,
                latest_event_id=first.id,
                payload_json=json.dumps(route.payload(), sort_keys=True, separators=(",", ":")),
            )
            self.fixture_execute(
                session,
                "INSERT INTO conversation_routing_attempts ("
                + ", ".join(fields)
                + ") VALUES ("
                + ", ".join(self.placeholder for _ in fields)
                + ")",
                tuple(fields.values()),
            )
            self.fixture_execute(
                session,
                "UPDATE conversation_routing_attempts SET state = "
                + self.placeholder
                + ", revision = 2, latest_event_id = "
                + self.placeholder
                + ", payload_json = "
                + self.placeholder
                + " WHERE attempt_id = "
                + self.placeholder,
                (changed.state, latest.id, json.dumps(changed.payload()), route.attempt_id),
            )
            with self.assertRaises(PendingInputConflict):
                store.active_route(conversation)

    def test_routing_digest_uses_its_registered_digest_contract(self):
        with self.transaction() as (_, store, __):
            self.assertIsNone(store.route_by_request("sha256:" + "a" * 64))
            with self.assertRaises(ValueError):
                store.route_by_request("a" * 64)
