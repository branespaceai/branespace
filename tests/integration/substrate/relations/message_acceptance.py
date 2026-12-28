"""Check atomic message acceptance, queue claims and ordered graph writes."""

import tempfile
from pathlib import Path
from uuid import uuid4

from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)


class MessageAcceptanceContract:
    """Check atomic message acceptance, queue claims and ordered graph writes."""

    def test_text_acceptance_publishes_graph_and_turn_together_and_rolls_back_together(self):
        self.check_message_acceptance(with_claim=False)

    def test_text_acceptance_links_the_exact_queue_claim_in_the_same_driver_write(self):
        self.check_message_acceptance(with_claim=True)

    def check_message_acceptance(self, *, with_claim):
        from datetime import UTC, datetime

        from branespace.app.services.agents.conversations.messages.message_graph import (
            prepare_text_blocks_content,
        )
        from branespace.app.services.agents.sessions.lifecycle.session_mutations import (
            create_session,
        )
        from branespace.app.services.agents.sessions.personal.acceptance import record_queued_turn
        from branespace.app.services.agents.sessions.personal.storage import PersonalTurnAccess
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE as profile,
        )
        from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnSelection
        from branespace.kernel.domain.governance.identity import PrincipalScope
        from branespace.kernel.domain.substrate.message_content import MESSAGE_CONTENT_SCHEMA_ID

        provider = self.provider()
        with provider.session() as session, session.transaction() as scope:
            local = initialize_local_identity_in_session(session, scope=scope)
            history = session.admitted_history
        principal = PrincipalScope(local.principal_id, local.private_space_id)
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        conversation = create_session(
            app_home=home,
            storage_provider=provider,
            clock=lambda: datetime(2026, 10, 6, 12, tzinfo=UTC),
            authority_scope="personal-native-proof",
            idempotency_key=str(uuid4()),
            actor_id="local.node.operator",
            origin="local.http",
        ).session.session_id
        selection = AgentSessionTurnSelection(
            "preset_" + "a" * 32,
            "rev_" + "b" * 32,
            "Native",
            "example.agent",
            "example.agent",
            "example.model",
            "example.model",
            "synthetic",
        )
        content = prepare_text_blocks_content(("committed text",))
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])

        class Abort(Exception):
            pass

        claim = None
        if with_claim:
            from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInput
            from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
            from branespace.kernel.domain.substrate.objects import ObjectId
            from tests.support.substrate.structured_content import create_managed_command

            with provider.session() as session, session.transaction() as scope:
                preset = create_managed_command(session, scope)
            raw = canonical_json_bytes(
                dict(
                    family="ordinary",
                    submission=dict(
                        preset_id=preset.preset_id,
                        preset_revision=preset.preset_revision,
                        goal=[dict(type="text", text="Synthetic pending input")],
                    ),
                )
            )
            with (
                provider.phase_session(expected_history=history) as owner,
                owner.admitted_transaction() as (session, scope, _),
            ):
                store = session.personal_inputs.bound(principal, scope)
                pending = store.put(
                    PendingInput(
                        str(uuid4()),
                        conversation,
                        "queue",
                        1,
                        "pending",
                        1,
                        ObjectId.from_bytes(raw).value,
                        "b" * 64,
                    ),
                    content=raw,
                )
                claim = store.advance(pending, state="dispatching")

        def accept(label):
            with (
                provider.phase_session(expected_history=history) as owner,
                owner.admitted_transaction() as (session, scope, _),
                meter.enabled(),
                meter.measure(label),
            ):
                queued = (
                    (session.personal_inputs.bound(principal, scope), claim) if with_claim else None
                )
                result = record_queued_turn(
                    registry=session.brane_commands,
                    content_store=session.structured_content,
                    transaction_scope=scope,
                    events=session.events,
                    turns=PersonalTurnAccess(session.personal_turns, principal, (profile,), scope),
                    session_id=conversation,
                    selection=selection,
                    conversation_authority_selection=selection,
                    stored_input=content,
                    execution_profile=profile,
                    origin="local.http",
                    actor_id="local.node.operator",
                    timestamp="2026-10-06T12:00:01.000Z",
                    queued_claim=queued,
                )
                if with_claim:
                    result, linked = result
                    self.assertEqual(linked, claim.advance(state="running", turn_id=result.turn_id))
                if label == "abort":
                    raise Abort(result)
                return result

        with self.assertRaises(Abort) as aborted:
            accept("abort")
        lost = aborted.exception.args[0]
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.turns.get(lost.turn_id))
            self.assertIsNone(session.branes.get_brane(lost.submitted_message_id))
            self.assertIsNone(session.events.get_event(lost.accepted_event_id))
            if with_claim:
                with session.personal_inputs.reader(principal) as queue:
                    self.assertEqual(queue.get(claim.input_id), claim)
        turn = accept("commit")
        if with_claim:
            other = create_session(
                app_home=home,
                storage_provider=provider,
                clock=lambda: datetime(2026, 10, 6, 13, tzinfo=UTC),
                authority_scope="personal-native-proof",
                idempotency_key=str(uuid4()),
                actor_id="local.node.operator",
                origin="local.http",
            ).session.session_id
            with (
                provider.phase_session(expected_history=history) as owner,
                owner.admitted_transaction() as (session, scope, _),
            ):
                queue = session.personal_inputs.bound(principal, scope)
                facts, missing = queue.snapshot_for_enqueue(conversation, str(uuid4()))
                self.assertIsNone(missing)
                self.assertEqual(
                    (facts.session.latest_turn_id, facts.inputs[0].turn_id),
                    (turn.turn_id, turn.turn_id),
                )
                other_facts, previous = queue.snapshot_for_enqueue(other, claim.input_id)
                self.assertEqual(other_facts.session.conversation_id, other)
                self.assertEqual(previous, claim.advance(state="running", turn_id=turn.turn_id))
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.turns.get(turn.turn_id), turn)
            if with_claim:
                with session.personal_inputs.reader(principal) as queue:
                    self.assertEqual(
                        queue.get(claim.input_id),
                        claim.advance(state="running", turn_id=turn.turn_id),
                    )
            message = session.branes.get_brane(turn.submitted_message_id)
            created, accepted = session.events.get_events(
                (message.source_event_id, turn.accepted_event_id)
            )
            self.assertLess(created.sequence, accepted.sequence)
            self.assertEqual(accepted.sequence, turn.accepted_event_sequence)
            self.assertEqual(
                session.structured_content.read(
                    brane_id=message.id,
                    schema_id=MESSAGE_CONTENT_SCHEMA_ID,
                    object_id=content.object_id,
                    max_bytes=len(content.content),
                ),
                content.content,
            )
        for label in ("abort", "commit"):
            writes = [
                call
                for call in meter.calls
                if call["window"] == label
                and call["method"] == "execute"
                and not call["driver_internal"]
                and any(s.endswith(":write_graph") for s in call["sites"])
                and any(s.endswith(":publish_turn_message") for s in call["sites"])
                and not any(s.endswith(":_receipt") for s in call["sites"])
            ]
            self.assertEqual(len(writes), 1)
            if with_claim:
                self.assertFalse(
                    any(
                        call["window"] == label
                        and any(s.endswith(":write_state") for s in call["sites"])
                        for call in meter.calls
                    )
                )
        self.assertTrue(meter.report()["valid"])
