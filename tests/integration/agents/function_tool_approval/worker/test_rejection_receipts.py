"""Canonical metadata for proposals refused before any tool Move."""

from __future__ import annotations

import json
import unittest
from contextlib import closing
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.agent_worker.session import AgentRunSequentialWorkerUnavailableError
from branespace.app.services.governance.connections.network.policy import (
    RemoteNetworkPolicyUnavailable,
)
from branespace.data_layer.sqlite.agents.delegations.tool_invocations import (
    ToolInvocationPersistenceError,
)
from branespace.data_layer.sqlite.agents.delegations.tool_proposal_rejections import (
    SQLiteToolProposalRejectionStore,
    ToolProposalRejectionPersistenceError,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.integration.agents.function_tool_approval.worker import test_host_session as host_fixture
from tests.integration.agents.function_tool_approval.worker import (
    test_remote_worker as worker_fixture,
)

EVENT = "kernel.agent_tool.proposal.rejected"


class FunctionToolRejectionReceiptTests(unittest.TestCase):
    def setUp(self):
        self.h = host_fixture.FunctionToolWorkerHostSessionTests()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.f = self.h.f

    def test_repaired_proposals_leave_only_metadata_receipts_before_one_tool_move(self):
        self.f.responses = [
            {
                "schema_version": 1,
                "response_kind": "malformed_proposal",
                "malformed_reason": "proposal_batch_unsupported",
            },
            self.f.proposal(arguments='{"message":42}'),
            self.f.proposal(),
            worker_fixture.FINAL,
        ]
        result, _, seen = self.h.execute()
        self.assertEqual(result.text_outputs, (worker_fixture.FINAL["assistant_text"],))
        self.assertEqual(len(seen), 1)
        events = self.f.h.events.list_events_by_type(event_types=(EVENT,))
        self.assertEqual(len(events), 2)
        self.assertEqual([event.payload["proposal_ordinal"] for event in events], [1, 2])
        self.assertEqual(
            [event.payload["diagnostic_code"] for event in events],
            ["proposal_batch_unsupported", "arguments_schema_invalid"],
        )
        self.assertIsNone(events[0].payload["binding_digest"])
        self.assertEqual(events[1].payload["binding_digest"], self.f.h.bindings.bindings[0].digest)
        for event in events:
            self.assertEqual(
                set(event.payload),
                {
                    "schema_version",
                    "revision",
                    "run_id",
                    "source_model_move_id",
                    "proposal_ordinal",
                    "binding_digest",
                    "diagnostic_code",
                },
            )
            self.assertEqual(event.source, "kernel.agent_tools")
            self.assertEqual(event.actor_id, self.f.h.identity.agent_provider_plugin_id)
        self.assertNotIn(
            "private", json.dumps(to_json_compatible([event.payload for event in events]))
        )
        self.f.worker.close()

    def test_denial_and_disabled_reuse_are_durable_and_cannot_be_invoked(self):
        self.f.responses = [self.f.proposal(), self.f.proposal(), worker_fixture.FINAL]
        _, receipt, seen = self.h.execute(decision="deny")
        self.assertEqual(receipt.state, "denied")
        self.assertEqual(seen, [])
        h = self.f.h
        events = h.events.list_events_by_type(event_types=(EVENT,))
        self.assertEqual(
            [event.payload["diagnostic_code"] for event in events],
            ["approval_denied", "tool_unavailable"],
        )
        self.f.worker.close()
        self.h.host.freeze_callbacks()
        with closing(connect_existing_database(database_path(h.home))) as connection:
            store = SQLiteToolProposalRejectionStore(
                connection, transactions=SQLiteUnitOfWork(connection)
            )
            self.assertEqual(store.list_for_run(h.run.id), events)
        with self.assertRaisesRegex(
            ToolInvocationPersistenceError, "tool_proposal_already_rejected"
        ):
            self.f.journal._store.available_call_ordinal(
                job_id=h.job.id,
                run_id=h.run.id,
                worker_generation=h.worker,
                source_model_move_id=events[0].payload["source_model_move_id"],
                proposal_id=str(uuid4()),
                binding_digest=h.bindings.bindings[0].digest,
                limits=self.f.journal._limits,
                argument_bytes=2,
                result_limit_bytes=65536,
            )
        with h.transactions.transaction():
            h.events.append(
                event_type=EVENT,
                actor_id=events[0].actor_id,
                source=events[0].source,
                payload=events[0].payload,
            )
        with self.assertRaises(ToolProposalRejectionPersistenceError):
            self.f.callbacks._rejections._store.list_for_run(h.run.id)

    def test_lost_rejection_acknowledgement_stops_without_a_tool_move_or_refusal_frame(self):
        with (
            patch.object(
                self.f.callbacks._rejections,
                "_readback",
                side_effect=RuntimeError("synthetic lost receipt acknowledgement"),
            ),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.h.execute(decision="deny")
        h = self.f.h
        events = h.events.list_events_by_type(event_types=(EVENT,))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].payload["diagnostic_code"], "approval_denied")
        self.assertEqual(self.h.deliveries, ["seal_base", "tool_model_inference"])
        self.assertEqual(self.f.callbacks.failure_kind, "transaction_outcome_unknown")
        moves = h.store.list_moves_for_run(h.run.id)
        self.assertEqual(len(moves), 1)
        self.assertIs(moves[0].state, MoveState.COMPLETED)
        self.assertIs(h.store.get_job(h.job.id).state, JobState.RUNNING)
        self.assertIs(h.store.get_run(h.run.id).state, RunState.RUNNING)
        self.assertTrue(self.h.host.prior_effect_or_commit_uncertainty_recorded())

    def test_post_reservation_known_failure_has_a_settlement_and_no_rejection_receipt(self):
        with patch.object(
            self.f.executor._network, "require_current", side_effect=RemoteNetworkPolicyUnavailable
        ):
            _, _, seen = self.h.execute()
        h = self.f.h
        self.assertEqual(seen, [])
        self.assertEqual(h.events.list_events_by_type(event_types=(EVENT,)), ())
        moves = h.store.list_moves_for_run(h.run.id)
        self.assertEqual(len(moves), 3)
        record = self.f.journal._store.get(moves[1].payload["invocation_id"])
        self.assertIsNone(record.dispatch)
        self.assertEqual(record.settlement["effect_certainty"], "no_effect")
        self.f.worker.close()
        self.h.host.freeze_callbacks()
        # An injected contradictory receipt is not accepted by canonical inspection.
        with h.transactions.transaction():
            h.events.append(
                event_type=EVENT,
                source="kernel.agent_tools",
                actor_id=h.identity.agent_provider_plugin_id,
                payload={
                    "schema_version": 1,
                    "revision": 1,
                    "run_id": h.run.id,
                    "source_model_move_id": moves[0].id,
                    "proposal_ordinal": 1,
                    "binding_digest": h.bindings.bindings[0].digest,
                    "diagnostic_code": "tool_unavailable",
                },
            )
        with self.assertRaises(ToolProposalRejectionPersistenceError):
            self.f.callbacks._rejections._store.list_for_run(h.run.id)

    def test_pending_approval_cannot_be_reported_as_a_rejection(self):
        original = self.f.owner.decide
        store = self.f.callbacks._rejections._store
        h = self.f.h

        def decide(proof):
            approval = self.f.owner._pending.review.approval
            with (
                h.transactions.transaction() as scope,
                self.assertRaises(ToolProposalRejectionPersistenceError),
            ):
                store.append(
                    scope=scope,
                    expected_job_id=h.job.id,
                    expected_binding_digest=h.binding.digest,
                    payload={
                        "schema_version": 1,
                        "revision": 1,
                        "run_id": h.run.id,
                        "source_model_move_id": approval.payload["source_model_move_id"],
                        "proposal_ordinal": 1,
                        "binding_digest": h.bindings.bindings[0].digest,
                        "diagnostic_code": "approval_denied",
                    },
                )
            self.assertEqual(h.events.list_events_by_type(event_types=(EVENT,)), ())
            return original(proof)

        with patch.object(self.f.owner, "decide", side_effect=decide):
            _, receipt, seen = self.h.execute()
        self.assertEqual(receipt.state, "approved")
        self.assertEqual(len(seen), 1)
        self.f.worker.close()
