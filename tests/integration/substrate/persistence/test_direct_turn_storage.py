"""Native direct-turn state conformance, separate from managed execution proof."""

import json
import os
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch

from branespace.app.services.agents.composition_presets import commands as preset_commands
from branespace.app.services.agents.composition_presets import queries as preset_queries
from branespace.app.services.agents.sessions.lifecycle.storage import create_conversation
from branespace.app.services.agents.sessions.lifecycle.submission import (
    claim_turn_in_current_transaction,
)
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDocument,
)
from branespace.kernel.domain.agents.routing.attempts import RoutingAttempt
from branespace.kernel.domain.agents.scheduling.records import Occurrence
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInput
from branespace.kernel.domain.agents.sessions.session_run_limits import accepted_turn_event_payload
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_EXECUTION_PROFILE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
    turn_event_payload,
)
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.composition_presets.agent_run import (
    AgentRunCompositionPresetRevisionConflict,
    AgentRunCompositionPresetService,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.substrate.persistence import test_conversation_storage as base
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.oracle_turns import prepare_turns

STAMP = "2026-10-05T12:00:00.000Z"
LATER = "2026-10-05T12:00:01.000Z"


def _uuid():
    return str(uuid.uuid4())


class DirectTurnContract:
    def preset_values(self, name="First"):
        return dict(
            display_name=name,
            agent_provider_id="ai.example.engine.run",
            agent_provider_plugin_id="ai.example.engine",
            model_provider_id="ai.example.model.default",
            model_provider_plugin_id="ai.example.model",
            model_id="test-model",
        )

    def test_selected_preset_commands_preserve_revision_default_pagination_and_tombstone(self):
        common = dict(home=self.home, storage_provider=self.provider, command_origin="local.cli")
        created = preset_commands.create_agent_run_composition_preset(
            **common, **self.preset_values(), preset_id_factory=lambda: "preset_" + "a" * 32
        ).preset
        second = preset_commands.create_agent_run_composition_preset(
            **common, **self.preset_values("Second"), preset_id_factory=lambda: "preset_" + "b" * 32
        ).preset
        default = preset_commands.set_default_agent_run_composition_preset(
            **common, preset_id=created.preset_id, expected_revision=created.revision
        )
        page = preset_queries.list_agent_run_composition_presets(
            home=self.home, storage_provider=self.provider, limit=1
        )
        self.assertEqual(page.presets, (created,))
        self.assertEqual(page.default, default.default)
        following = preset_queries.list_agent_run_composition_presets(
            home=self.home,
            storage_provider=self.provider,
            after_preset_id=page.next_after_preset_id,
        )
        self.assertEqual(following.presets, (second,))
        updated = preset_commands.replace_agent_run_composition_preset(
            **common,
            preset_id=created.preset_id,
            expected_revision=created.revision,
            **self.preset_values("Updated"),
        ).preset
        with self.assertRaises(preset_commands.AgentRunCompositionPresetCommandConflict):
            preset_commands.delete_agent_run_composition_preset(
                **common, preset_id=created.preset_id, expected_revision=created.revision
            )
        preset_commands.clear_default_agent_run_composition_preset(
            **common,
            expected_preset_id=created.preset_id,
            expected_preset_revision=created.revision,
        )
        deleted = preset_commands.delete_agent_run_composition_preset(
            **common, preset_id=created.preset_id, expected_revision=updated.revision
        ).preset
        self.assertEqual(deleted.status, "deleted")
        self.assertEqual(
            preset_queries.get_agent_run_composition_preset(
                home=self.home, storage_provider=self.provider, preset_id=created.preset_id
            ),
            deleted,
        )
        final = preset_queries.list_agent_run_composition_presets(
            home=self.home, storage_provider=self.provider
        )
        self.assertEqual(final.presets, (second,))
        self.assertIsNone(final.default)

    def test_preset_lost_acknowledgement_is_not_reclassified_and_can_be_inspected(self):
        provider = self.provider

        class LostAcknowledgement:
            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as session:
                    yield session
                raise TransactionCommitOutcomeUnknownError("injected after confirmed test commit")

        preset_id = "preset_" + "c" * 32
        with self.assertRaises(preset_commands.AgentRunCompositionPresetCommandOutcomeUnknown):
            preset_commands.create_agent_run_composition_preset(
                home=self.home,
                storage_provider=LostAcknowledgement(),
                command_origin="local.cli",
                **self.preset_values(),
                preset_id_factory=lambda: preset_id,
            )
        self.assertEqual(
            preset_queries.get_agent_run_composition_preset(
                home=self.home, storage_provider=self.provider, preset_id=preset_id
            ).preset_id,
            preset_id,
        )

    def test_preset_commands_do_not_bypass_explicit_falsy_provider_or_origin_policy(self):
        class ForbiddenProvider:
            def __bool__(self):
                return False

            def session(self, **_kwargs):
                raise AssertionError("explicit provider selected")

        with self.assertRaisesRegex(AssertionError, "explicit provider selected"):
            preset_commands.create_agent_run_composition_preset(
                home=self.home,
                storage_provider=ForbiddenProvider(),
                command_origin="local.cli",
                **self.preset_values(),
            )
        with self.assertRaises(preset_commands.AgentRunCompositionPresetCommandError):
            preset_commands.create_agent_run_composition_preset(
                home=self.home,
                storage_provider=ForbiddenProvider(),
                command_origin="plugin",
                **self.preset_values(),
            )

    def conversation(self):
        return create_conversation(
            clock=base._clock,
            authority_scope="proof",
            idempotency_key=_uuid(),
            actor_id="local.node.operator",
            origin="local.http",
            provider=self.provider,
        )[0].conversation_id

    def graph(self, session):
        return BraneRegistryService(
            branes=session.branes,
            relations=session.relations,
            events=session.events,
            transactions=session.transactions,
        )

    def fact(self, session, record, state, **payload):
        return session.events.append(
            event_type="kernel.conversation.turn." + state,
            actor_id="local.node.operator",
            source=AGENT_SESSION_TURN_EVENT_SOURCE,
            payload=turn_event_payload(
                {
                    "turn_id": record.turn_id,
                    "conversation_id": record.conversation_id,
                    "previous_revision": record.revision,
                    **payload,
                }
            ),
        )

    def queued(self, session, scope, conversation_id):
        graph = self.graph(session)
        turn = graph.create_brane_in_current_transaction(
            scope=scope, brane_type="core.conversation.turn", actor_id="local.node.operator"
        )
        message = graph.create_brane_in_current_transaction(
            scope=scope, brane_type="core.message", actor_id="local.node.operator"
        )
        selection = AgentSessionTurnSelection(
            preset_id="preset_" + "a" * 32,
            preset_revision="rev_" + "a" * 32,
            preset_display_name="Synthetic",
            agent_provider_id="test.agent",
            agent_provider_plugin_id="test.agent",
            model_provider_id="test.model",
            model_provider_plugin_id="test.model",
            model_id="synthetic",
        )
        event = session.events.append(
            event_type="kernel.conversation.turn.accepted",
            actor_id="local.node.operator",
            source=AGENT_SESSION_TURN_EVENT_SOURCE,
            payload=accepted_turn_event_payload(
                {
                    "turn_id": turn.id,
                    "conversation_id": conversation_id,
                    "submitted_message_id": message.id,
                    "submitted_content_object_id": "a" * 64,
                    "execution_profile": AGENT_SESSION_EXECUTION_PROFILE,
                    "command_origin": "local.http",
                    "preset_id": selection.preset_id,
                    "preset_revision": selection.preset_revision,
                    "agent_provider_id": selection.agent_provider_id,
                    "agent_provider_plugin_id": selection.agent_provider_plugin_id,
                    "conversation_authority_agent_provider_id": selection.agent_provider_id,
                    "conversation_authority_agent_provider_plugin_id": selection.agent_provider_plugin_id,
                    "web_presenter_session_id": None,
                    "model_provider_id": selection.model_provider_id,
                    "model_provider_plugin_id": selection.model_provider_plugin_id,
                    "model_id": selection.model_id,
                    "attachments": [],
                    "attachment_egress_confirmed": False,
                }
            ),
        )
        return session.turns.insert_queued(
            AgentSessionTurnRecord(
                turn_id=turn.id,
                conversation_id=conversation_id,
                submitted_message_id=message.id,
                submitted_content_object_id="a" * 64,
                selection=selection,
                state="queued",
                revision=1,
                command_origin="local.http",
                accepted_event_id=event.id,
                accepted_event_sequence=event.sequence,
                latest_event_id=event.id,
                latest_event_sequence=event.sequence,
                reason_code="accepted",
                reason="Synthetic fixture accepted.",
                created_at=STAMP,
                updated_at=STAMP,
            )
        )

    def new_turn(self):
        conversation = self.conversation()
        with self.provider.session() as session, session.transactions.transaction() as scope:
            session.require_participants(scope)
            session.intake.require_direct_submission_available(conversation, "direct", scope=scope)
            return self.queued(session, scope, conversation)

    def claim(self, session, record):
        return claim_turn_in_current_transaction(
            turns=session.turns,
            events=session.events,
            record=record,
            generation_id=_uuid(),
            timestamp=LATER,
        )

    def test_claim_and_unknown_state_survive_restart_with_activity_metadata(self):
        record = self.new_turn()
        with self.reopen().session() as session, session.transactions.transaction() as scope:
            session.require_participants(scope)
            running = self.claim(session, record)
            event = self.fact(session, running, "outcome_unknown")
            final = session.turns.mark_terminal(
                turn_id=record.turn_id,
                expected_revision=running.revision,
                state=AgentSessionTurnState.OUTCOME_UNKNOWN,
                event_id=event.id,
                event_sequence=event.sequence,
                reason_code="unknown",
                reason="External result is uncertain.",
                timestamp=LATER,
                agent_run_invocation_id=None,
                job_id=None,
                run_id=None,
                move_id=None,
            )
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.turns.get(record.turn_id), final)
            metadata = session.conversations.get_session(record.conversation_id)
            self.assertEqual(metadata.turn_count, 1)
            self.assertEqual(metadata.latest_turn_state, AgentSessionTurnState.OUTCOME_UNKNOWN)
            self.assertIsNone(metadata.active_turn_id)
            self.assertEqual(metadata.updated_at, LATER)
            self.assertEqual(
                session.turns.list_for_conversation(
                    conversation_id=record.conversation_id, limit=10
                ),
                (final,),
            )
            self.assertEqual(
                session.turns.list_for_conversation(
                    conversation_id=record.conversation_id,
                    limit=10,
                    after_sequence=record.accepted_event_sequence,
                ),
                (),
            )

    def test_concurrent_claim_publishes_one_dispatch_event(self):
        record = self.new_turn()

        def claim(_):
            try:
                with (
                    self.provider.session() as session,
                    session.transactions.transaction() as scope,
                ):
                    session.require_participants(scope)
                    return self.claim(session, record)
            except AgentSessionTurnValidationError:
                return None

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(claim, range(2)))
        self.assertEqual(sum(result is not None for result in results), 1)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                len(
                    session.events.list_events_by_type(
                        event_types=("kernel.conversation.turn.dispatch_started",)
                    )
                ),
                1,
            )

    def test_output_publication_requires_complete_runtime_and_cancellation_fences_stale_revision(
        self,
    ):
        record = self.new_turn()
        with self.provider.session() as session, session.transactions.transaction() as scope:
            session.require_participants(scope)
            running = self.claim(session, record)
            event = self.fact(session, running, "cancellation_requested")
            cancelled = session.turns.mark_cancellation_requested(
                turn_id=record.turn_id,
                expected_revision=running.revision,
                event_id=event.id,
                event_sequence=event.sequence,
                timestamp=LATER,
            )
            event = self.fact(session, cancelled, "cancelled")
            with self.assertRaises(AgentSessionTurnValidationError):
                session.turns.mark_terminal(
                    turn_id=record.turn_id,
                    expected_revision=running.revision,
                    state=AgentSessionTurnState.FAILED,
                    event_id=event.id,
                    event_sequence=event.sequence,
                    reason_code="failed",
                    reason="Synthetic failure.",
                    timestamp=LATER,
                    agent_run_invocation_id=None,
                    job_id=None,
                    run_id=None,
                    move_id=None,
                )
            final = session.turns.mark_cancelled(
                turn_id=record.turn_id,
                expected_revision=cancelled.revision,
                expected_state=cancelled.state,
                event_id=event.id,
                event_sequence=event.sequence,
                timestamp=LATER,
            )
        self.assertEqual(final.state, AgentSessionTurnState.CANCELLED)

    def test_completed_turn_runtime_and_output_are_one_transaction(self):
        record = self.new_turn()
        with self.provider.session() as session, session.transactions.transaction() as scope:
            session.require_participants(scope)
            running = self.claim(session, record)
            runtime = RuntimeService(
                runtime=session.runtime, events=session.events, transactions=session.transactions
            )
            job = runtime.create_job_in_current_transaction(
                scope=scope, job_type="test", payload={}, actor_id="test"
            )
            runtime.transition_job_in_current_transaction(
                scope=scope, job_id=job.id, state=JobState.RUNNING, actor_id="test"
            )
            run = runtime.create_run_in_current_transaction(
                scope=scope, job_id=job.id, actor_id="test"
            )
            runtime.transition_run_in_current_transaction(
                scope=scope, run_id=run.id, state=RunState.RUNNING, actor_id="test"
            )
            move = runtime.create_move_in_current_transaction(
                scope=scope, run_id=run.id, move_type="test", payload={}, actor_id="test"
            )
            runtime.transition_move_in_current_transaction(
                scope=scope, move_id=move.id, state=MoveState.RUNNING, actor_id="test"
            )
            output = self.graph(session).create_brane_in_current_transaction(
                scope=scope, brane_type="core.message", actor_id="test"
            )
            invocation_id = _uuid()
            event = self.fact(
                session,
                running,
                "completed",
                agent_run_invocation_id=invocation_id,
                job_id=job.id,
                run_id=run.id,
                move_id=move.id,
                output_message_id=output.id,
                output_content_object_id="b" * 64,
            )
            final = session.turns.mark_terminal(
                turn_id=record.turn_id,
                expected_revision=running.revision,
                state=AgentSessionTurnState.COMPLETED,
                event_id=event.id,
                event_sequence=event.sequence,
                reason_code="completed",
                reason="Synthetic output persisted.",
                timestamp=LATER,
                agent_run_invocation_id=invocation_id,
                job_id=job.id,
                run_id=run.id,
                move_id=move.id,
                output_message_id=output.id,
                output_content_object_id="b" * 64,
            )
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.turns.get(record.turn_id), final)
            self.assertEqual(session.runtime.get_move(move.id).run_id, run.id)
            self.assertIsNotNone(session.branes.get_brane(output.id))

    def test_failure_rolls_back_turn_graph_and_events(self):
        conversation = self.conversation()
        with (
            self.assertRaises(LookupError),
            self.provider.session() as session,
            session.transactions.transaction() as scope,
        ):
            session.require_participants(scope)
            record = self.queued(session, scope, conversation)
            raise LookupError("injected")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.turns.get(record.turn_id))
            self.assertIsNone(session.branes.get_brane(record.turn_id))
            self.assertEqual(session.conversations.get_session(conversation).turn_count, 0)

    def test_replaced_participants_are_rejected_for_write_and_snapshot(self):
        with self.provider.session() as owner, self.provider.session() as foreign:
            for name in (
                "turns",
                "presets",
                "runtime",
                "intake",
                "permissions",
                "connections",
                "enrolled_nodes",
            ):
                with patch.object(owner, name, getattr(foreign, name)):
                    with (
                        self.assertRaises(TransactionScopeError),
                        owner.transactions.transaction() as scope,
                    ):
                        owner.require_participants(scope)
                    with self.assertRaises(TransactionScopeError), owner.read_snapshot():
                        pass

    def test_preset_owner_cas_history_default_and_delete(self):
        document = AgentRunCompositionPresetDocument(
            display_name="One",
            agent_provider_id="test.agent",
            agent_provider_plugin_id="test.agent",
            model_provider_id="test.model",
            model_provider_plugin_id="test.model",
            model_id="test",
        )
        preset_id = "preset_" + uuid.uuid4().hex
        with self.provider.session() as session:
            service = AgentRunCompositionPresetService(
                presets=session.presets, events=session.events, transactions=session.transactions
            )
            args = dict(
                preset_id=preset_id,
                timestamp=STAMP,
                command_origin="local.http",
                actor_id="local.node.operator",
            )
            first = service.create(document=document, **args).record
            service.set_default(
                preset_id=preset_id,
                expected_revision=first.revision,
                timestamp=STAMP,
                command_origin="local.http",
                actor_id="local.node.operator",
            )
            second = service.replace(
                document=replace(document, display_name="Two"),
                expected_revision=first.revision,
                **args,
            ).record
            with self.assertRaises(AgentRunCompositionPresetRevisionConflict):
                service.replace(document=document, expected_revision=first.revision, **args)
            self.assertEqual(session.presets.get_default().preset_revision, first.revision)
            service.delete(expected_revision=second.revision, **args)
            self.assertIsNone(session.presets.get_default())
            self.assertEqual(
                session.presets.list_records(limit=10, after_preset_id=None, include_deleted=False),
                (),
            )
            self.assertEqual(len(base.command_events(session.events)), 5)

    def seed_intake(self, session, scope, conversation, kind, active=True, projection=True):
        if kind == "routing":
            record = RoutingAttempt(
                attempt_id=_uuid(),
                session_id=conversation,
                router_profile_id="preset_" + "a" * 32,
                router_profile_revision="rev_" + "a" * 32,
                request_key_digest="sha256:" + uuid.uuid4().hex * 2,
                request_digest="sha256:" + "b" * 64,
                submitted_content_object_id="c" * 64,
                state="reserved" if active else "cancelled",
            )
            source, event_type = "kernel.profile_routing", "kernel.profile_routing.attempt.updated"
            table = "conversation_routing_attempts"
            payload = dict(
                attempt_id=record.attempt_id,
                conversation_id=conversation,
                request_key_digest=record.request_key_digest,
                state=record.state,
                revision=record.revision,
                turn_id=None,
                payload_json=json.dumps(record.payload()),
            )
        elif kind == "pending":
            from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
            from branespace.kernel.domain.substrate.objects import ObjectId
            from tests.support.substrate.structured_content import create_managed_command

            command = create_managed_command(session, scope)
            content = canonical_json_bytes(
                {
                    "family": "ordinary",
                    "submission": {
                        "preset_id": command.preset_id,
                        "preset_revision": command.preset_revision,
                        "goal": [{"type": "text", "text": "Synthetic intake request"}],
                    },
                }
            )
            record = PendingInput(
                input_id=_uuid(),
                session_id=conversation,
                mode="queue",
                revision=1,
                state="pending" if active else "removed",
                position=1,
                command_object_id=ObjectId.from_bytes(content).value,
                request_digest="b" * 64,
            )
            source, event_type = "kernel.conversation_inputs", "kernel.conversation_inputs.updated"
            table, payload = "conversation_pending_inputs", record.payload()
        else:
            definition = session.events.append(
                event_type="kernel.scheduling.definition",
                actor_id="local.node.operator",
                source="kernel.scheduling",
                payload=dict(schedule_id=_uuid(), content_object_id="a" * 64),
            )
            self.insert(
                session,
                "scheduled_task_definitions",
                dict(definition_id=definition.id, **definition.payload),
            )
            record = Occurrence(
                occurrence_id=_uuid(),
                definition_id=definition.id,
                revision=1,
                due_at="2026-10-05T12:00:00Z",
                state="claimed" if active else "skipped",
                session_id=conversation,
            )
            source, event_type = "kernel.scheduling", "kernel.scheduling.occurrence"
            table, payload = "scheduled_occurrences", record.payload()
        event = session.events.append(
            event_type=event_type,
            source=source,
            actor_id="local.node.operator",
            payload=record.payload(),
        )
        if kind in {"routing", "pending"}:
            session.branes.create_brane(
                brane_id=record.attempt_id if kind == "routing" else record.input_id,
                brane_type="test.intake",
                source_event_id=event.id,
            )
        if kind == "pending":
            session.personal_inputs._commands.publish(
                brane_id=record.input_id, raw=content, scope=scope
            )
        if projection:
            self.insert(session, table, dict(**payload, latest_event_id=event.id))

    def insert(self, session, table, record):
        marker = "%s" if hasattr(self, "destination") else "?"
        session._connection.execute(
            f"INSERT INTO {table} ({', '.join(record)}) VALUES ({', '.join(marker for _ in record)})",
            tuple(record.values()),
        )

    def test_direct_guard_rejects_active_intake_and_accepts_terminal_history(self):
        for kind in ("routing", "pending", "schedule"):
            for active in (False, True):
                with self.subTest(kind=kind, active=active):
                    conversation = self.conversation()
                    with (
                        self.provider.session() as session,
                        session.transactions.transaction() as scope,
                    ):
                        session.require_participants(scope)
                        self.seed_intake(session, scope, conversation, kind, active)
                        if active:
                            with self.assertRaises(AgentSessionTurnValidationError):
                                session.intake.require_direct_submission_available(
                                    conversation, "direct", scope=scope
                                )
                        else:
                            session.intake.require_direct_submission_available(
                                conversation, "direct", scope=scope
                            )

    def test_intake_revision_history_uses_constant_binds_and_only_latest_facts(self):
        from branespace.kernel.services.runtime.direct_intake import require_direct_intake_available

        conversation = self.conversation()
        with self.provider.session() as session, session.transactions.transaction() as scope:
            session.require_participants(scope)
            self.seed_intake(session, scope, conversation, "pending")
            prior = session.events.list_events_by_type(
                event_types=("kernel.conversation_inputs.updated",)
            )[-1]
            payload = dict(prior.payload)
            for revision in range(2, 19):
                payload.update(revision=revision, state="removed" if revision == 18 else "pending")
                event = session.events.append(
                    event_type=prior.event_type,
                    source=prior.source,
                    actor_id=prior.actor_id,
                    payload=payload,
                )
            marker = "%s" if hasattr(self, "destination") else "?"
            session._connection.execute(
                "UPDATE conversation_pending_inputs SET revision=18, state='removed', latest_event_id="
                + marker,
                (event.id,),
            )
            if not hasattr(self, "destination"):
                import sqlite3

                session._connection.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 16)
            with patch(
                type(session.intake).__module__ + ".require_direct_intake_available",
                wraps=require_direct_intake_available,
            ) as validate:
                session.intake.require_direct_submission_available(
                    conversation, "direct", scope=scope
                )
                self.assertEqual(validate.call_args.kwargs["events"], [])
                inspected, _ = session.intake._facts(
                    conversation, claims={"pending": payload["input_id"]}
                )
                self.assertEqual(tuple(value.id for value in inspected), (event.id,))

    def test_terminal_projection_cannot_hide_active_canonical_intake(self):
        conversation = self.conversation()
        with self.provider.session() as session, session.transactions.transaction() as scope:
            session.require_participants(scope)
            self.seed_intake(session, scope, conversation, "pending")
            session._connection.execute("UPDATE conversation_pending_inputs SET state = 'removed'")
            with self.assertRaises(AgentSessionTurnValidationError):
                session.intake.require_direct_submission_available(
                    conversation, "direct", scope=scope
                )

    def test_latest_canonical_intake_cannot_be_hidden_by_stale_terminal_projection(self):
        conversation = self.conversation()
        with self.provider.session() as session, session.transactions.transaction() as scope:
            session.require_participants(scope)
            self.seed_intake(session, scope, conversation, "schedule", active=False)
            previous = session.events.list_events_by_type(
                event_types=("kernel.scheduling.occurrence",)
            )[-1]
            payload = dict(previous.payload)
            payload.update(state="claimed", revision=payload["revision"] + 1)
            session.events.append(
                event_type=previous.event_type,
                source=previous.source,
                actor_id="local.node.operator",
                payload=payload,
            )
            with self.assertRaises(AgentSessionTurnValidationError):
                session.intake.require_direct_submission_available(
                    conversation, "direct", scope=scope
                )

    def test_guard_rejects_missing_projection_reserved_key_and_foreign_scope(self):
        conversation = self.conversation()
        with self.provider.session() as session, session.transactions.transaction() as scope:
            for key in ("pending-input-x", "routed-turn-x", "scheduled-x"):
                with self.assertRaises(AgentSessionTurnValidationError):
                    session.intake.require_direct_submission_available(
                        conversation, key, scope=scope
                    )
            self.seed_intake(session, scope, conversation, "pending", projection=False)
            with self.assertRaises(AgentSessionTurnValidationError):
                session.intake.require_direct_submission_available(
                    conversation, "direct", scope=scope
                )
        with self.provider.session() as session, self.assertRaises(TransactionScopeError):
            session.intake.require_direct_submission_available(conversation, "direct", scope=scope)


class SQLiteDirectTurnTests(DirectTurnContract, unittest.TestCase):
    setUp = base.SQLiteConversationStorageTests.setUp
    reopen = base.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLDirectTurnTests(DirectTurnContract, unittest.TestCase):
    def test_native_turn_mutations_refuse_unowned_or_foreign_manager(self):
        from branespace.data_layer.postgresql.agents.conversations.turns import (
            PostgreSQLAgentSessionTurnStore,
        )
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        record = self.new_turn()
        with self.provider.session() as session:
            values = dict(
                turn_id=record.turn_id,
                expected_revision=record.revision,
                generation_id=_uuid(),
                event_id=record.latest_event_id,
                event_sequence=record.latest_event_sequence,
                timestamp=LATER,
            )
            with self.assertRaises(TransactionScopeError):
                session.turns.mark_running(**values)
            foreign = PostgreSQLAgentSessionTurnStore(
                session._connection,
                PostgreSQLUnitOfWork(session._connection),
                session.conversations,
            )
            with session.transactions.transaction(), self.assertRaises(TransactionScopeError):
                foreign.mark_running(**values)

    setUp = base.PostgreSQLConversationStorageTests.setUp
    reopen = base.PostgreSQLConversationStorageTests.reopen


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleDirectTurnTests(unittest.TestCase):
    setUp = prepare_turns
    conversation = DirectTurnContract.conversation
    graph = DirectTurnContract.graph
    fact = DirectTurnContract.fact
    queued = DirectTurnContract.queued
    claim = DirectTurnContract.claim

    def reopen(self):
        from tests.support.substrate.oracle_turns import OracleTurnFixtureProvider

        return OracleTurnFixtureProvider(self.native)

    def new_turn(self):
        # This contract starts at canonical acceptance, not intake authorization.
        conversation = self.conversation()
        with self.provider.session() as session, session.transaction() as scope:
            return self.queued(session, scope, conversation)

    def test_claim_and_unknown_state_survive_restart_with_activity_metadata(self):
        DirectTurnContract.test_claim_and_unknown_state_survive_restart_with_activity_metadata(self)

    def test_concurrent_claim_publishes_one_dispatch_event(self):
        DirectTurnContract.test_concurrent_claim_publishes_one_dispatch_event(self)

    def test_output_publication_requires_complete_runtime_and_cancellation_fences_stale_revision(
        self,
    ):
        DirectTurnContract.test_output_publication_requires_complete_runtime_and_cancellation_fences_stale_revision(
            self
        )

    def test_completed_turn_runtime_and_output_are_one_transaction(self):
        DirectTurnContract.test_completed_turn_runtime_and_output_are_one_transaction(self)

    def test_failure_rolls_back_turn_graph_and_events(self):
        DirectTurnContract.test_failure_rolls_back_turn_graph_and_events(self)

    def test_existing_turn_port_parameters_match(self):
        import inspect

        from branespace.kernel.ports.agents.direct_turns import DirectConversationTurnStore

        def shape(method):
            return tuple(
                (name, value.kind, value.default)
                for name, value in inspect.signature(method).parameters.items()
                if name != "self"
            )

        with self.provider.session() as session:
            for name, method in vars(DirectConversationTurnStore).items():
                if not name.startswith("_") and callable(method):
                    self.assertEqual(shape(getattr(session.turns, name)), shape(method))

    def test_canonical_inventory_and_history_reject_a_missing_projection(self):
        from branespace.data_layer.oracle.database.statements import execute

        first = self.new_turn()
        with self.provider.session() as session:
            self.assertEqual(session.turns.active_for_conversation(first.conversation_id), first)
            self.assertEqual(session.turns.latest_for_conversation(first.conversation_id), first)
            self.assertEqual(session.turns.get_session(first.conversation_id).turn_count, 1)
            history = dict(conversation_id=first.conversation_id, before_sequence=None, limit=10)
            self.assertEqual(session.turns.history_before(**history), ())
            with session.transaction():
                event = self.fact(session, first, "cancelled")
                final = session.turns.mark_cancelled(
                    turn_id=first.turn_id,
                    expected_revision=1,
                    expected_state=first.state,
                    event_id=event.id,
                    event_sequence=event.sequence,
                    timestamp=LATER,
                )
            self.assertIsNone(session.turns.active_for_conversation(first.conversation_id))
            self.assertEqual(session.turns.latest_for_conversation(first.conversation_id), final)
            self.assertEqual(session.turns.history_before(**history), (final,))
            self.assertEqual(
                session.turns.history_before(
                    **(history | {"before_sequence": first.accepted_event_sequence})
                ),
                (),
            )
            with session.transaction():
                execute(
                    session.connection,
                    "DELETE FROM conversation_agent_turns WHERE turn_id=:turn_id",
                    {"turn_id": first.turn_id},
                )
            for read in (
                lambda: session.turns.get(first.turn_id),
                lambda: session.turns.latest_for_conversation(first.conversation_id),
                lambda: session.turns.history_before(**history),
            ):
                with self.assertRaises(AgentSessionTurnValidationError):
                    read()

    def test_turn_access_requires_matching_connection_history_and_writer(self):
        from branespace.data_layer.oracle.agents.conversations.turns import (
            OracleAgentSessionTurnStore,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        first = self.new_turn()
        with self.provider.session() as session, self.provider.session() as other:
            values = dict(
                turn_id=first.turn_id,
                expected_revision=1,
                generation_id=_uuid(),
                event_id=first.latest_event_id,
                event_sequence=first.latest_event_sequence,
                timestamp=LATER,
            )
            with self.assertRaises(TransactionScopeError):
                session.turns.mark_running(**values)
            with session.read_snapshot(), self.assertRaises(TransactionScopeError):
                session.turns.mark_running(**values)
            foreign = OracleAgentSessionTurnStore(
                other.connection, session.transactions, other.conversations, history=other.history
            )
            with session.read_snapshot(), self.assertRaises(TransactionScopeError):
                foreign.get(first.turn_id)
            with (
                patch.object(session.turns, "_history", other.history),
                self.assertRaises(TransactionScopeError),
            ):
                session.turns.get(first.turn_id)
            current = session.history.current()
            with (
                patch.object(
                    session.turns,
                    "_expected_history",
                    replace(current, identity=replace(current.identity, store_id=_uuid())),
                ),
                self.assertRaises(CoreStorageUnavailable),
            ):
                session.turns.get(first.turn_id)

    def test_native_history_immutability_and_single_active_slot(self):
        from oracledb import DatabaseError, IntegrityError

        from branespace.data_layer.oracle.database.statements import execute

        first = self.new_turn()
        with self.provider.session() as session:
            before = session.events.head_sequence()
            with self.assertRaises(IntegrityError), session.transaction() as scope:
                self.queued(session, scope, first.conversation_id)
            self.assertEqual(session.events.head_sequence(), before)
            with self.assertRaises(DatabaseError), session.transaction():
                execute(
                    session.connection,
                    "UPDATE conversation_agent_turns SET history_id=:history_id WHERE turn_id=:turn_id",
                    {"history_id": _uuid(), "turn_id": first.turn_id},
                )
            self.assertEqual(session.turns.get(first.turn_id), first)

    def test_canonical_selection_cannot_be_rewritten_by_the_projection(self):
        from branespace.data_layer.oracle.database.statements import execute

        first = self.new_turn()
        with self.provider.session() as session, session.transaction():
            execute(
                session.connection,
                "UPDATE conversation_agent_turns SET model_id='forged' WHERE turn_id=:turn_id",
                {"turn_id": first.turn_id},
            )
        with self.provider.session() as session, self.assertRaises(AgentSessionTurnValidationError):
            session.turns.get(first.turn_id)

    def test_later_canonical_tail_and_malformed_acceptance_cannot_be_hidden(self):
        first = self.new_turn()
        with self.provider.session() as session:
            with self.assertRaisesRegex(LookupError, "discard"), session.transaction():
                generation = _uuid()
                dispatch = self.fact(session, first, "dispatch_started", generation_id=generation)
                self.fact(session, first, "cancelled")
                with self.assertRaises(AgentSessionTurnValidationError):
                    session.turns.mark_running(
                        turn_id=first.turn_id,
                        expected_revision=1,
                        generation_id=generation,
                        event_id=dispatch.id,
                        event_sequence=dispatch.sequence,
                        timestamp=LATER,
                    )
                raise LookupError("discard")
            for turn_id in ([first.turn_id], None, True):
                with (
                    self.native.without_message_projection_for_corruption(),
                    self.assertRaisesRegex(LookupError, "discard"),
                    session.transaction(),
                ):
                    session.events.append(
                        event_type="kernel.conversation.turn.accepted",
                        source=AGENT_SESSION_TURN_EVENT_SOURCE,
                        actor_id="local.node.operator",
                        payload={"turn_id": turn_id, "conversation_id": first.conversation_id},
                    )
                    with self.assertRaises(AgentSessionTurnValidationError):
                        session.turns.active_for_conversation(first.conversation_id)
                    raise LookupError("discard")
            self.assertEqual(session.turns.get(first.turn_id), first)
