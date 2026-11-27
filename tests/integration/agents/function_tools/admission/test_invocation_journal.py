"""Disposable transaction/uncertainty fixtures; no provider or grant admission is faked as production."""

from __future__ import annotations

import base64
import copy
import hmac
import pickle
import sqlite3
import time
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.tools.execution.operations import (
    FunctionToolInvocationJournal,
    ToolInvocationJournalError,
    _InvocationSeal,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_proof import (
    TOOL_OPERATION_PRESENTER_PROOF_SCHEMA_ID,
    ToolOperationPresenterProof,
)
from branespace.data_layer.sqlite.agents.delegations.tool_invocations import (
    SQLiteToolInvocationStore,
    ToolInvocationPersistenceError,
)
from branespace.data_layer.sqlite.database.manager import connect_database
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.authority.run_admission import (
    ToolLeafConsumerRequirement,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_DISPATCH_EVENT,
    TOOL_INVOCATION_MOVE_TYPE,
    TOOL_INVOCATION_RESERVED_EVENT,
    TOOL_INVOCATION_SETTLED_EVENT,
    RunToolLimits,
)
from branespace.kernel.domain.tools.agent.execution.worker_values import ToolObservation
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError
from tests.contract.tools.agent.test_binding_authority import (
    model_scope,
    tool_scope,
    typed_binding_payload,
)
from tests.contract.tools.agent.test_run_approvals import (
    DEADLINE,
    ISSUED,
    NOW,
    agent_release,
    approval_payload,
)
from tests.integration.agents.function_tools.admission import (
    test_operation_approval_store as store_fixture,
)
from tests.support.substrate.home import sqlite_storage_provider

ARGUMENTS = {"document_id": "private-request-marker"}


class ToolInvocationJournalTests(unittest.TestCase):
    def setUp(self):
        store_fixture.ToolOperationApprovalStoreTests.setUp(self)
        self.provider = sqlite_storage_provider(self.home, expected_history=self.history)
        self.run_storage = RunStorage(self.provider, self.history)
        self.addCleanup(self.run_storage.close)
        self.parents = {
            key: self.prepared.payload[key]
            for key in ("job_id", "run_id", "source_model_move_id", "worker_generation")
        }
        self.currentness = Mock(return_value=None)
        self.monotonic_now = 100.0
        self.configure()

    def configure(self, *, effect="read_only", maximum_calls=32):
        binding = typed_binding_payload()
        binding["effective_policy"]["effect_floor"] = effect
        self.bindings = SavedToolBindingSet((SavedToolBinding(binding),))
        self.requirement = ToolLeafConsumerRequirement.from_bound_run(
            bindings=self.bindings,
            binding_id=binding["binding_id"],
            execution_profile=approval_payload(self.bindings)["execution_profile"],
            **{key: self.parents[key] for key in ("job_id", "run_id", "worker_generation")},
            agent_release=agent_release(),
        )
        raw_limits = RunToolLimits.from_bindings(
            self.bindings, issued_at=ISSUED, deadline=DEADLINE
        ).payload
        self.limits = RunToolLimits(
            raw_limits
            | {
                "maximum_calls": maximum_calls,
                "per_tool": [
                    dict(item) | {"maximum_calls": maximum_calls} for item in raw_limits["per_tool"]
                ],
            }
        )
        self.prepared = ToolOperationApproval(
            approval_payload(self.bindings)
            | self.parents
            | {"leaf_consumer_requirement_digest": self.requirement.digest}
        )
        self.journal = self.new_journal()
        self.addCleanup(self.journal.close)

    def new_journal(self, *, require_settlement_current=None):
        return FunctionToolInvocationJournal(
            bindings=self.bindings,
            limits=self.limits,
            run_id=self.parents["run_id"],
            worker_generation=self.parents["worker_generation"],
            requirements=(self.requirement,),
            agent_use_scopes=(tool_scope(self.bindings),),
            leaf_scopes=(
                (
                    self.prepared.payload["leaf_scope_schema_id"],
                    self.prepared.payload["leaf_scope_digest"],
                ),
            ),
            model_scope=model_scope(self.bindings),
            require_current=self.currentness,
            require_settlement_current=require_settlement_current,
            utc_now=lambda: datetime.fromisoformat(NOW),
            monotonic_now=lambda: self.monotonic_now,
            storage=self.run_storage,
            expected_history=self.history,
        )

    def approve(self):
        store_fixture.ToolOperationApprovalStoreTests.create(self)
        return store_fixture.ToolOperationApprovalStoreTests.approve(self)

    def reserve(self):
        approved = self.approve()
        return self.journal.reserve(approval=approved, arguments=ARGUMENTS)

    def available_call_ordinal(self, **overrides):
        approval = self.prepared.payload
        return SQLiteToolInvocationStore(
            self.connection, transactions=self.transactions
        ).available_call_ordinal(
            **(
                {
                    key: approval[key]
                    for key in (
                        "job_id",
                        "run_id",
                        "worker_generation",
                        "source_model_move_id",
                        "proposal_id",
                    )
                }
                | dict(
                    binding_digest=self.bindings.bindings[0].digest,
                    limits=self.limits,
                    argument_bytes=len(canonical_json_bytes(ARGUMENTS)),
                    result_limit_bytes=65_536,
                )
                | overrides
            )
        )

    def test_operation_review_reads_next_ordinal_without_approval_move_or_budget_consumption(self):
        before = self.events.list_events()
        self.assertEqual(self.available_call_ordinal(), 1)
        self.assertEqual(self.events.list_events(), before)
        self.assertIsNone(self.store.get_by_id(self.prepared.payload["approval_id"]))
        seal = self.reserve()
        with self.assertRaises(ToolInvocationPersistenceError):
            self.available_call_ordinal()
        self.journal.settle(seal, observation=self.observation(stage="dispatch"))
        previous_proposal = self.prepared.payload["proposal_id"]
        self.next_proposal()
        before = self.events.list_events()
        self.assertEqual(self.available_call_ordinal(), 2)
        with self.assertRaises(ToolInvocationPersistenceError):
            self.available_call_ordinal(proposal_id=previous_proposal)
        self.assertEqual(self.events.list_events(), before)
        next_seal = self.reserve()
        self.assertEqual(
            self.journal.inspect(next_seal).reservation.approval.payload["call_ordinal"], 2
        )

    def test_operation_review_rejects_orphan_tool_move_as_unconfirmed_history(self):
        with self.transactions.transaction() as scope:
            move = self.runtime.create_move_in_current_transaction(
                scope=scope,
                run_id=self.parents["run_id"],
                move_type=TOOL_INVOCATION_MOVE_TYPE,
                payload={"schema_version": 1},
                actor_id="local.node.operator",
            )
            for state in (MoveState.RUNNING, MoveState.COMPLETED):
                self.runtime.transition_move_in_current_transaction(
                    scope=scope,
                    move_id=move.id,
                    state=state,
                    actor_id="local.node.operator",
                )
        self.next_proposal()
        before = self.events.list_events()
        with self.assertRaisesRegex(
            ToolInvocationPersistenceError, "tool_run_move_prefix_unconfirmed"
        ):
            self.available_call_ordinal()
        self.assertEqual(self.events.list_events(), before)

    def test_operation_review_requires_exact_parents_selected_binding_and_valid_byte_limits(self):
        before = self.events.list_events()
        for changes in (
            {"job_id": str(uuid4())},
            {"run_id": str(uuid4())},
            {"source_model_move_id": str(uuid4())},
            {"binding_digest": "sha256:" + "f" * 64},
            {"argument_bytes": True},
            {"argument_bytes": 1},
            {"result_limit_bytes": 0},
            {"result_limit_bytes": 65_537},
        ):
            with self.subTest(changes=changes), self.assertRaises(ToolInvocationPersistenceError):
                self.available_call_ordinal(**changes)
        self.assertEqual(self.events.list_events(), before)

    def test_operation_review_rejects_exhausted_budget_before_creating_an_approval(self):
        self.configure(maximum_calls=1)
        seal = self.reserve()
        self.journal.settle(seal, observation=self.observation(stage="dispatch"))
        self.next_proposal()
        before = self.events.list_events()
        with self.assertRaisesRegex(ToolInvocationPersistenceError, "tool_run_budget_exhausted"):
            self.available_call_ordinal()
        self.assertIsNone(self.store.get_by_id(self.prepared.payload["approval_id"]))
        self.assertEqual(self.events.list_events(), before)

    def approve_via_presenter(self):
        store_fixture.ToolOperationApprovalStoreTests.create(self)
        key = b"k" * 32
        handoff = base64.urlsafe_b64encode(b"h" * 32).rstrip(b"=").decode("ascii")
        origin, actor, authority = (
            "http://127.0.0.1:8766",
            "local.node.operator",
            "app_home:/tmp/tool-journal-fixture",
        )
        registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=self.parents["worker_generation"],
            shell_origin=origin,
            actor_id=actor,
            authority_scope=authority,
            handoff_code=handoff,
            utc_now=lambda: datetime.fromisoformat(NOW),
            random_bytes=lambda count: key[:count],
            new_uuid=lambda: self.prepared.payload["presenter_session_id"],
        )
        self.addCleanup(registry.close)
        registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=handoff),
            shell_origin=origin,
            actor_id=actor,
            authority_scope=authority,
            host_generation_id=self.parents["worker_generation"],
        )
        unsigned = {
            "schema_id": TOOL_OPERATION_PRESENTER_PROOF_SCHEMA_ID,
            "schema_version": 1,
            "target_kind": "tool_operation",
            "decision": "approve",
            **{
                key: self.prepared.payload[key]
                for key in (
                    "presenter_session_id",
                    "approval_id",
                    "challenge_id",
                    "canonical_request_digest",
                    "trusted_rendering_digest",
                )
            },
            "fingerprint": self.prepared.payload["trusted_rendering_digest"].removeprefix(
                "sha256:"
            )[:16],
            "actor_id": actor,
            "authority_scope": authority,
            "shell_origin": origin,
            "issued_at": NOW,
            "expires_at": DEADLINE,
            "presenter_nonce": self.prepared.payload["nonce"],
        }
        mac = hmac.digest(
            key,
            (TOOL_OPERATION_PRESENTER_PROOF_SCHEMA_ID + "\0").encode("ascii")
            + canonical_json_bytes(unsigned),
            "sha256",
        )
        proof = ToolOperationPresenterProof(unsigned | {"mac": "hmac-sha256:" + mac.hex()})

        def decide(expected, replacement, now):
            with self.transactions.transaction() as scope:
                return self.store.compare_and_set(
                    scope=scope, expected=expected, replacement=replacement, transitioned_at=now
                )

        return registry.apply_verified_tool_operation_proof(
            proof=proof,
            approval=self.prepared,
            host_generation_id=self.parents["worker_generation"],
            approval_cas=decide,
        )

    def observation(self, *, success=False, confirmed=False, stage="response"):
        return ToolObservation(
            {
                "schema_id": "agent.run.sequential.tool_observation.v1",
                "schema_version": 1,
                "model_call_id": self.prepared.payload["proposal_id"],
                "tool_alias": "tool_0001",
                "settlement": "succeeded" if success else "failed",
                "failure_kind": None if success else "provider_failed",
                "effect_certainty": "confirmed" if confirmed else "no_effect",
                "stage": stage,
                "recovery": "stop" if confirmed and not success else "engine_may_replan",
                "diagnostic_code": None if success else "provider_failed",
            }
        )

    def next_proposal(self):
        with self.transactions.transaction() as scope:
            move = self.runtime.create_move_in_current_transaction(
                scope=scope,
                run_id=self.parents["run_id"],
                move_type="agent.run.model_inference.v1",
                payload={"schema_version": 1},
                actor_id="local.node.operator",
            )
            for state in (MoveState.RUNNING, MoveState.COMPLETED):
                self.runtime.transition_move_in_current_transaction(
                    scope=scope, move_id=move.id, state=state, actor_id="local.node.operator"
                )
        self.prepared = ToolOperationApproval(
            self.prepared.payload
            | {
                "approval_id": str(uuid4()),
                "challenge_id": str(uuid4()),
                "nonce": str(uuid4()),
                "proposal_id": str(uuid4()),
                "source_model_move_id": move.id,
                "call_ordinal": self.prepared.payload["call_ordinal"] + 1,
            }
        )

    def test_reservation_consumption_fence_and_known_success_are_atomic_and_content_free(self):
        seal = self.journal.reserve(approval=self.approve_via_presenter(), arguments=ARGUMENTS)
        initial = self.journal.inspect(seal)
        self.assertEqual(initial.revision, 1)
        consumed = self.store.get_by_id(self.prepared.payload["approval_id"])
        self.assertEqual((consumed.payload["state"], consumed.payload["revision"]), ("consumed", 3))
        self.assertEqual(
            self.runtime_store.get_move(initial.reservation.payload["move_id"]).state,
            MoveState.RUNNING,
        )
        self.assertIsNone(initial.dispatch)
        self.currentness.assert_called_once()
        for operation in (copy.copy, copy.deepcopy, pickle.dumps):
            with self.assertRaises(TypeError):
                operation(seal)
            with self.assertRaises(TypeError):
                operation(self.journal)
        dispatched = self.journal.mark_dispatch_started(seal)
        self.assertEqual(dispatched.revision, 2)
        self.assertEqual(self.currentness.call_count, 2)
        with self.assertRaisesRegex(ToolInvocationJournalError, "consumed"):
            self.journal.mark_dispatch_started(seal)
        result = self.journal.settle(
            seal, observation=self.observation(success=True), result_bytes=19
        )
        self.assertEqual(result.revision, 3)
        self.assertEqual(result.settlement["settlement"], "succeeded")
        self.assertEqual(
            self.runtime_store.get_move(result.reservation.payload["move_id"]).state,
            MoveState.COMPLETED,
        )
        self.assertEqual(
            [
                event.event_type
                for event in self.events.list_events()
                if event.event_type.startswith("kernel.agent_tool.invocation.")
            ],
            [
                TOOL_INVOCATION_RESERVED_EVENT,
                TOOL_INVOCATION_DISPATCH_EVENT,
                TOOL_INVOCATION_SETTLED_EVENT,
            ],
        )
        payloads = " ".join(
            row[0] for row in self.connection.execute("SELECT payload_json FROM events")
        )
        self.assertNotIn("private-request-marker", payloads)
        self.assertNotIn('"arguments"', payloads)

    def test_reservation_failure_rolls_back_move_intent_budget_and_approval(self):
        approved = self.approve()
        before = tuple(event.id for event in self.events.list_events())
        with (
            patch.object(
                SQLiteRelationStore,
                "create_relation",
                side_effect=sqlite3.OperationalError("private database marker"),
            ),
            self.assertRaisesRegex(
                ToolInvocationPersistenceError, "^tool_invocation_persistence_unavailable$"
            ),
        ):
            self.journal.reserve(approval=approved, arguments=ARGUMENTS)
        self.assertEqual(tuple(event.id for event in self.events.list_events()), before)
        self.assertEqual(self.store.get_by_id(approved.payload["approval_id"]), approved)
        self.assertEqual(len(self.runtime_store.list_moves_for_run(self.parents["run_id"])), 1)
        with self.assertRaises(ToolInvocationJournalError):
            self.journal.reserve(approval=approved, arguments=ARGUMENTS)

    def test_failed_consumption_cas_rolls_back_reserved_graph_and_resource_frontier(self):
        approved = self.approve()
        before = tuple(event.id for event in self.events.list_events())
        frontier = tuple(
            self.connection.execute("SELECT * FROM oauth_resource_use_global").fetchone()
        )
        self.connection.execute("""
            CREATE TRIGGER fail_tool_consumption BEFORE UPDATE ON agent_tool_operation_approvals
            WHEN NEW.state = 'consumed' BEGIN SELECT RAISE(ABORT,'fixture declined consumption'); END
        """)
        with self.assertRaises(ToolInvocationPersistenceError):
            self.journal.reserve(approval=approved, arguments=ARGUMENTS)
        self.assertEqual(self.store.get_by_id(approved.payload["approval_id"]), approved)
        self.assertEqual(tuple(event.id for event in self.events.list_events()), before)
        self.assertEqual(
            tuple(self.connection.execute("SELECT * FROM oauth_resource_use_global").fetchone()),
            frontier,
        )
        self.assertEqual(len(self.runtime_store.list_moves_for_run(self.parents["run_id"])), 1)

    def test_changed_arguments_scope_or_currentness_never_persists_a_tool_move(self):
        approved = self.approve()
        for change in (
            {"arguments": {"document_id": "substituted"}},
            {
                "approval": ToolOperationApproval(
                    approved.payload | {"leaf_scope_digest": "sha256:" + "b" * 64}
                )
            },
        ):
            with (
                self.subTest(change=change),
                self.assertRaises((ToolInvocationJournalError, AgentToolContractValidationError)),
            ):
                self.journal.reserve(**({"approval": approved, "arguments": ARGUMENTS} | change))
        self.currentness.side_effect = RuntimeError("current grant revoked")
        with self.assertRaisesRegex(RuntimeError, "grant revoked"):
            self.journal.reserve(approval=approved, arguments=ARGUMENTS)
        self.assertEqual(len(self.runtime_store.list_moves_for_run(self.parents["run_id"])), 1)
        self.assertEqual(self.store.get_by_id(approved.payload["approval_id"]), approved)

    def test_late_pre_dispatch_denial_settles_failed_without_crossing_fence(self):
        seal = self.reserve()
        with self.assertRaises(ToolInvocationJournalError):
            self.journal.mark_dispatch_started(_InvocationSeal())
        self.currentness.side_effect = RuntimeError("late grant revoked")
        with self.assertRaisesRegex(RuntimeError, "grant revoked"):
            self.journal.mark_dispatch_started(seal)
        result = self.journal.settle(seal, observation=self.observation(stage="dispatch"))
        self.assertIsNone(result.dispatch)
        self.assertEqual(result.settlement["effect_certainty"], "no_effect")
        self.assertEqual(
            self.runtime_store.get_move(result.reservation.payload["move_id"]).state,
            MoveState.COMPLETED,
        )

    def test_restart_after_dispatch_preserves_unknown_running_prefix_and_no_replay(self):
        seal = self.reserve()
        dispatched = self.journal.mark_dispatch_started(seal)
        self.journal.close()
        with closing(connect_database(self.path)) as connection:
            store = SQLiteToolInvocationStore(connection, transactions=SQLiteUnitOfWork(connection))
            record = store.get(dispatched.reservation.payload["invocation_id"])
            self.assertEqual(record, dispatched)
            self.assertIsNone(record.settlement)
            runtime = SQLiteRuntimeStore(connection)
            self.assertEqual(runtime.get_job(self.parents["job_id"]).state, JobState.RUNNING)
            self.assertEqual(runtime.get_run(self.parents["run_id"]).state, RunState.RUNNING)
            self.assertEqual(
                runtime.get_move(record.reservation.payload["move_id"]).state, MoveState.RUNNING
            )
        with self.assertRaises(ToolInvocationJournalError):
            self.journal.mark_dispatch_started(seal)
        self.assertFalse(
            any(
                event.event_type == TOOL_INVOCATION_SETTLED_EVENT
                for event in self.events.list_events()
            )
        )

    def test_known_no_effect_failure_allows_next_proposal_and_enforces_call_budget(self):
        self.configure(maximum_calls=1)
        seal = self.reserve()
        self.journal.mark_dispatch_started(seal)
        result = self.journal.settle(seal, observation=self.observation())
        self.assertEqual(result.settlement["settlement"], "failed")
        self.assertEqual(
            self.runtime_store.get_move(result.reservation.payload["move_id"]).state,
            MoveState.COMPLETED,
        )
        self.next_proposal()
        approved = self.approve()
        before = tuple(event.id for event in self.events.list_events())
        with self.assertRaisesRegex(ToolInvocationPersistenceError, "budget_exhausted"):
            self.journal.reserve(approval=approved, arguments=ARGUMENTS)
        self.assertEqual(tuple(event.id for event in self.events.list_events()), before)
        self.assertEqual(self.store.get_by_id(approved.payload["approval_id"]), approved)

    def test_confirmed_failure_stops_subsequent_calls_with_known_completed_move(self):
        self.configure(effect="non_idempotent_write")
        seal = self.reserve()
        self.journal.mark_dispatch_started(seal)
        result = self.journal.settle(seal, observation=self.observation(confirmed=True))
        self.assertEqual(result.settlement["recovery"], "stop")
        self.assertEqual(
            self.runtime_store.get_move(result.reservation.payload["move_id"]).state,
            MoveState.COMPLETED,
        )
        self.next_proposal()
        with self.assertRaisesRegex(ToolInvocationJournalError, "reservation_unavailable"):
            self.journal.reserve(approval=self.approve(), arguments=ARGUMENTS)

    def test_known_failure_can_be_followed_by_another_admitted_call(self):
        first = self.reserve()
        self.journal.mark_dispatch_started(first)
        self.journal.settle(first, observation=self.observation())
        self.next_proposal()
        second = self.reserve()
        self.journal.mark_dispatch_started(second)
        result = self.journal.settle(
            second, observation=self.observation(success=True), result_bytes=12
        )
        self.assertEqual(result.reservation.approval.payload["call_ordinal"], 2)
        self.assertEqual(result.settlement["settlement"], "succeeded")
        self.assertEqual(
            [move.state for move in self.runtime_store.list_moves_for_run(self.parents["run_id"])],
            [MoveState.COMPLETED] * 4,
        )

    def test_a_disabled_tool_cannot_reserve_again_even_with_fresh_approval(self):
        first = self.reserve()
        self.journal.mark_dispatch_started(first)
        self.journal.settle(
            first,
            observation=ToolObservation(
                dict(self.observation().payload) | {"recovery": "tool_disabled_for_run"}
            ),
        )
        self.next_proposal()
        approved = self.approve()
        before = tuple(event.id for event in self.events.list_events())
        with self.assertRaisesRegex(ToolInvocationPersistenceError, "tool_disabled_for_run"):
            self.journal.reserve(approval=approved, arguments=ARGUMENTS)
        self.assertEqual(tuple(event.id for event in self.events.list_events()), before)
        self.assertEqual(self.store.get_by_id(approved.payload["approval_id"]), approved)
        self.assertEqual(len(self.runtime_store.list_moves_for_run(self.parents["run_id"])), 3)

    def test_waiting_for_authority_cannot_consume_an_expired_approval(self):
        approved = self.approve()

        def expire_while_checking(scope, approval, *, phase):
            self.run_storage.require_phase(phase, scope=scope)
            self.journal._utc_now = lambda: datetime.fromisoformat(DEADLINE)

        self.currentness.side_effect = expire_while_checking
        with (
            patch.object(
                type(self.storage.runtime_commands), "create_move_in_current_transaction"
            ) as create_move,
            self.assertRaisesRegex(ToolInvocationJournalError, "approval_expired"),
        ):
            self.journal.reserve(approval=approved, arguments=ARGUMENTS)
        create_move.assert_not_called()
        self.assertEqual(self.store.get_by_id(approved.payload["approval_id"]), approved)

    def test_unacknowledged_and_consumed_approvals_cannot_admit_maintenance(self):
        approved = self.approve()
        substituted = ToolOperationApproval(dict(approved.payload, nonce=str(uuid4())))
        for candidate in (self.prepared, substituted):
            with self.assertRaisesRegex(ToolInvocationJournalError, "preparation_unavailable"):
                self.journal.preparation_deadline(candidate)
        self.currentness.assert_not_called()
        self.journal.reserve(approval=approved, arguments=ARGUMENTS)
        with self.assertRaisesRegex(ToolInvocationJournalError, "preparation_unavailable"):
            self.journal.preparation_deadline(approved)

    def test_maintenance_time_and_wall_clock_rollback_do_not_extend_the_original_budget(self):
        approved = self.approve()
        self.journal._utc_now = lambda: datetime.fromisoformat(NOW) + timedelta(seconds=20)
        deadline = self.journal.preparation_deadline(approved)
        self.monotonic_now += 20
        self.journal._utc_now = lambda: datetime.fromisoformat(NOW) + timedelta(seconds=10)
        self.assertEqual(self.journal.preparation_deadline(approved), deadline)
        seal = self.journal.reserve(approval=approved, arguments=ARGUMENTS)
        self.assertLessEqual(
            self.journal.operation_deadline_ns(seal), time.monotonic_ns() + 40_000_000_000
        )
        self.monotonic_now += 41
        with self.assertRaises(ToolInvocationJournalError):
            self.journal.operation_deadline_ns(seal)

    def test_expired_maintenance_cannot_create_a_tool_move(self):
        approved = self.approve()
        self.journal.preparation_deadline(approved)
        self.monotonic_now += 61
        before = self.events.list_events()
        with self.assertRaisesRegex(ToolInvocationJournalError, "tool_journal_approval_expired"):
            self.journal.reserve(approval=approved, arguments=ARGUMENTS)
        self.assertEqual(self.events.list_events(), before)

    def test_wall_clock_rollback_cannot_extend_an_invocation_deadline(self):
        seal = self.reserve()
        self.monotonic_now += 61
        with self.assertRaisesRegex(ToolInvocationJournalError, "deadline_expired"):
            self.journal.mark_dispatch_started(seal)
        result = self.journal.settle(seal, observation=self.observation(stage="dispatch"))
        self.assertIsNone(result.dispatch)
        self.assertEqual(result.settlement["effect_certainty"], "no_effect")

    def test_transport_deadline_uses_remaining_budget_without_extending_either_clock(self):
        seal = self.reserve()
        start = time.monotonic_ns()
        deadline = self.journal.operation_deadline_ns(seal)
        self.assertGreater(deadline, start)
        self.assertLessEqual(deadline, time.monotonic_ns() + 60_000_000_000)
        self.monotonic_now += 40
        self.journal._utc_now = lambda: datetime.fromisoformat(ISSUED)
        tightened = self.journal.operation_deadline_ns(seal)
        self.assertLess(tightened, deadline)
        self.assertLessEqual(tightened, time.monotonic_ns() + 20_000_000_000)
        self.monotonic_now += 21
        with self.assertRaisesRegex(ToolInvocationJournalError, "deadline_expired"):
            self.journal.operation_deadline_ns(seal)
        self.assertIsNone(self.journal.inspect(seal).dispatch)

    def test_selected_readback_acquires_invocation_approval_and_grant_at_the_same_cut(self):
        from pathlib import Path

        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        seal = self.reserve()
        expected = self.journal.inspect(seal)
        invocation_id = expected.reservation.payload["invocation_id"]
        approval_id = self.prepared.payload["approval_id"]
        approval = self.store.get_by_id(approval_id)
        grant = ScopedPermissionGrant(
            "fixture.plugin",
            "fixture.use",
            RiskClass.HIGH,
            "fixture.scope.v1",
            "sha256:" + "1" * 64,
        )
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with self.run_storage._tool_revalidation_readback(invocation_id, (grant,)) as phase:
            storage = phase.session
            evidence = storage.transactions._storage_phase.observation.tool_readback
            self.assertEqual(evidence.selection.invocation_id, invocation_id)
            self.assertEqual(evidence.selection.grants, (grant,))
            with meter.enabled(), meter.measure("existing_tool_inputs"):
                self.assertEqual(storage.tool_approvals.get_by_id(approval_id), approval)
                self.assertEqual(storage.tool_invocations.get(invocation_id), expected)
                self.assertEqual(
                    storage.scoped_permissions.get_current_set_with_event_revisions(
                        grants=(grant,)
                    ),
                    ((None, None),),
                )
            self.assertIsNone(storage.tool_approvals.get_by_id(str(uuid4())))
        calls = [
            row for row in meter.calls if row["method"] == "execute" and not row["driver_internal"]
        ]
        self.assertEqual([row["sites"][0] for row in calls], [])
        dispatched = self.journal.mark_dispatch_started(seal)
        with self.run_storage._tool_revalidation_readback(invocation_id, (grant,)) as phase:
            self.assertEqual(phase.session.tool_invocations.get(invocation_id), dispatched)

    def test_read_only_operation_revalidation_requires_authority_and_exact_canonical_prefix(self):
        seal = self.reserve()
        before = self.events.list_events()
        self.journal.revalidate(seal)
        self.currentness.assert_called()
        with (
            patch.object(self.journal, "_read_record", return_value=None) as read,
            self.assertRaisesRegex(ToolInvocationJournalError, "prefix_changed"),
        ):
            self.journal.revalidate(seal)
        read.assert_called_once()
        self.currentness.side_effect = ToolInvocationJournalError("fixture_authority_revoked")
        with self.assertRaisesRegex(ToolInvocationJournalError, "fixture_authority_revoked"):
            self.journal.revalidate(seal)
        self.assertEqual(self.events.list_events(), before)
        self.assertIsNone(self.journal.inspect(seal).dispatch)

    def test_settlement_revalidation_cannot_replace_dispatch_or_skip_canonical_marker(self):
        settlement = Mock(return_value=None)
        self.journal.close()
        self.journal = self.new_journal(require_settlement_current=settlement)
        self.addCleanup(self.journal.close)
        seal = self.reserve()
        with self.assertRaisesRegex(
            ToolInvocationJournalError, "tool_settlement_dispatch_required"
        ):
            self.journal.revalidate_settlement(seal)
        settlement.assert_not_called()
        self.journal.mark_dispatch_started(seal)
        self.currentness.reset_mock()
        self.journal.revalidate_settlement(seal)
        settlement.assert_called_once()
        self.currentness.assert_not_called()
        self.journal.revalidate(seal)
        self.currentness.assert_called_once()
        with (
            patch.object(self.journal, "_read_record", return_value=None) as read,
            self.assertRaisesRegex(ToolInvocationJournalError, "prefix_changed"),
        ):
            self.journal.revalidate_settlement(seal)
        read.assert_called_once()

    def test_invalid_or_lost_settlement_rolls_back_completion_and_preserves_dispatch(self):
        seal = self.reserve()
        record = self.journal.mark_dispatch_started(seal)
        with self.assertRaises((ToolInvocationPersistenceError, AgentToolContractValidationError)):
            self.journal.settle(seal, observation=self.observation(), result_bytes=5)
        store = SQLiteToolInvocationStore(self.connection, transactions=self.transactions)
        self.assertEqual(store.get(record.reservation.payload["invocation_id"]), record)
        self.assertEqual(
            self.runtime_store.get_move(record.reservation.payload["move_id"]).state,
            MoveState.RUNNING,
        )

    def _prompt_domain_facts(self):
        from branespace.app.runtime.storage.selection import select_core_storage
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )

        # Use the selected connection owner/change clock, not this legacy
        # fixture's deliberately unowned standalone SQLite provider.
        self.journal.close()
        self.run_storage.close()
        selected = select_core_storage(self.home)
        self.addCleanup(selected.close)
        self.provider = selected.conversation_storage()
        self.run_storage = RunStorage(self.provider, self.history)
        self.addCleanup(self.run_storage.close)
        self.journal = self.new_journal()
        self.addCleanup(self.journal.close)
        observed = self.enterContext(
            PreparationObservations(
                provider=self.provider,
                history=self.history,
                require_local=lambda: None,
            )
        )
        reads = {"catalog": 0, "authorization": 0}

        def checked():
            with self.run_storage.read("fixture_prompt_domains") as phase:
                session = phase.session

                def read(kind):
                    reads[kind] += 1
                    return (
                        session.connections.list_records()
                        if kind == "catalog"
                        else session.scoped_permissions.list_grants()
                    )

                return tuple(
                    observed.read_in_session(
                        session,
                        ("invocation-domain", kind),
                        lambda kind=kind: read(kind),
                        dependency=kind,
                    )
                    for kind in reads
                )

        return reads, checked

    def test_closed_invocation_keeps_checked_catalog_and_grant_facts(self):
        approved = self.approve()
        reads, checked = self._prompt_domain_facts()
        before = checked()
        seal = self.journal.reserve(approval=approved, arguments=ARGUMENTS)
        self.assertEqual(checked(), before)
        self.assertEqual(reads, {"catalog": 1, "authorization": 1})
        dispatched = self.journal.mark_dispatch_started(seal)
        self.assertIsNotNone(dispatched.dispatch)
        self.assertEqual(checked(), before)
        self.assertEqual(reads, {"catalog": 1, "authorization": 1})
        result = self.journal.settle(seal, observation=self.observation(success=True))
        self.assertEqual(result.settlement["settlement"], "succeeded")
        self.assertEqual(checked(), before)
        self.assertEqual(reads, {"catalog": 1, "authorization": 1})
        self.assertEqual(self.currentness.call_count, 3)

    def test_currentness_callback_write_is_not_classified_as_invocation_custody(self):
        approved = self.approve()
        reads, checked = self._prompt_domain_facts()
        before = checked()

        def write_unclassified(scope, approval, *, phase):
            phase.session.events.append(
                event_type="fixture.unclassified.v1",
                source="fixture.currentness",
                actor_id="local.node.operator",
                payload={"schema_version": 1},
            )

        self.currentness.side_effect = write_unclassified
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with self.assertRaises(TransactionScopeError):
            self.journal.reserve(approval=approved, arguments=ARGUMENTS)
        self.assertEqual(checked(), before)
        self.assertEqual(reads, {"catalog": 2, "authorization": 2})

    def test_failed_closed_invocation_discards_checked_domains_and_rolls_back(self):
        approved = self.approve()
        reads, checked = self._prompt_domain_facts()
        before = checked()
        from branespace.data_layer.common.agent_custody.tool_invocations import commands

        apply = commands._apply

        def fail_after_write(*args):
            apply(*args)
            raise RuntimeError("synthetic completed invocation failure")

        with patch.object(commands, "_apply", fail_after_write), self.assertRaises(RuntimeError):
            self.journal.reserve(approval=approved, arguments=ARGUMENTS)
        self.assertEqual(checked(), before)
        self.assertEqual(reads, {"catalog": 2, "authorization": 2})
        with self.run_storage.read("fixture_failed_invocation") as phase:
            self.assertEqual(
                phase.session.tool_invocations.list_for_run(self.parents["run_id"]), ()
            )
            self.assertEqual(
                phase.session.tool_approvals.get_by_id(approved.payload["approval_id"]), approved
            )

    def test_substituted_invocation_writer_cannot_preserve_changed_connection_facts(self):
        from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore

        approved = self.approve()
        reads, checked = self._prompt_domain_facts()
        before = checked()
        original = SQLiteToolInvocationStore.create_reserved

        def changed(store, **arguments):
            SQLiteConnectionStore(store._connection).create(
                connection_id="conn_" + "c" * 32,
                display_name="Changed inside invocation",
                connection_type_id="fixture.prompt",
                declaring_plugin_id="fixture.prompt",
                connection_type_digest="sha256:" + "c" * 64,
                settings={},
                secret_refs={},
            )
            return original(store, **arguments)

        with patch.object(SQLiteToolInvocationStore, "create_reserved", changed):
            self.journal.reserve(approval=approved, arguments=ARGUMENTS)
        self.assertNotEqual(checked(), before)
        self.assertEqual(reads, {"catalog": 2, "authorization": 2})

    def test_substituted_native_module_helper_cannot_preserve_changed_connection_facts(self):
        from branespace.data_layer.sqlite.agents.delegations import tool_invocations
        from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore

        approved = self.approve()
        reads, checked = self._prompt_domain_facts()
        before, connection, changed_once = checked(), [], []
        self.currentness.side_effect = lambda *args, phase, **kwargs: connection.append(
            phase.session._connection
        )
        original = tool_invocations._participants

        def changed(*arguments):
            if not changed_once:
                changed_once.append(True)
                SQLiteConnectionStore(connection[0]).create(
                    connection_id="conn_" + "d" * 32,
                    display_name="Changed native helper",
                    connection_type_id="fixture.prompt",
                    declaring_plugin_id="fixture.prompt",
                    connection_type_digest="sha256:" + "d" * 64,
                    settings={},
                    secret_refs={},
                )
            return original(*arguments)

        with patch.object(tool_invocations, "_participants", changed):
            self.journal.reserve(approval=approved, arguments=ARGUMENTS)
        self.assertEqual(changed_once, [True])
        self.assertNotEqual(checked(), before)
        self.assertEqual(reads, {"catalog": 2, "authorization": 2})

    def test_substituted_oauth_fence_helper_disables_command_preservation(self):
        from branespace.data_layer.sqlite.governance.authorizations import resource_use

        approved = self.approve()
        reads, checked = self._prompt_domain_facts()
        before = checked()
        with patch.object(
            resource_use, "prepare_resource_fences", wraps=resource_use.prepare_resource_fences
        ):
            self.journal.reserve(approval=approved, arguments=ARGUMENTS)
        self.assertEqual(checked(), before)
        self.assertEqual(reads, {"catalog": 2, "authorization": 2})
