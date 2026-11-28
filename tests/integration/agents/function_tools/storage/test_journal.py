"""Real serial journal transactions; synthetic authority, no external effects."""

import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.tools.execution.operations import (
    FunctionToolInvocationJournal,
    ToolInvocationJournalError,
)
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.ports.tools.approvals import (
    ToolApprovalCompareAndSetError,
    ToolApprovalPersistenceError,
)
from branespace.kernel.ports.tools.invocations import ToolInvocationPersistenceError
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.agents.function_tool_preparation.storage.fixture import drop_native_namespace
from tests.integration.agents.function_tools.admission import test_invocation_journal as existing
from tests.integration.agents.function_tools.admission import (
    test_operation_approval_store as approvals,
)
from tests.integration.agents.function_tools.authority_contracts.invocation_dispatch import (
    DispatchAdmissionChecks,
)
from tests.integration.substrate.persistence import test_conversation_storage as native


class SelectedJournalFixture:
    configure = existing.ToolInvocationJournalTests.configure
    observation = existing.ToolInvocationJournalTests.observation

    def arrange_runtime(self):
        with self.provider.session() as storage, storage.transaction() as scope:
            runtime = RuntimeService(
                runtime=storage.runtime,
                events=storage.events,
                transactions=storage.transactions,
            )
            self.history = storage.history.current(scope=scope)
            job = runtime.create_job_in_current_transaction(
                scope=scope,
                job_type="agent.run.v1",
                payload={"schema_version": 1},
                actor_id="local.node.operator",
            )
            runtime.transition_job_in_current_transaction(
                scope=scope, job_id=job.id, state=JobState.RUNNING, actor_id="local.node.operator"
            )
            run = runtime.create_run_in_current_transaction(
                scope=scope, job_id=job.id, actor_id="local.node.operator"
            )
            runtime.transition_run_in_current_transaction(
                scope=scope, run_id=run.id, state=RunState.RUNNING, actor_id="local.node.operator"
            )
            move = runtime.create_move_in_current_transaction(
                scope=scope,
                run_id=run.id,
                move_type="agent.run.model_inference.v1",
                payload={"schema_version": 1},
                actor_id="local.node.operator",
            )
            for state in (MoveState.RUNNING, MoveState.COMPLETED):
                runtime.transition_move_in_current_transaction(
                    scope=scope, move_id=move.id, state=state, actor_id="local.node.operator"
                )
        self.parents = {
            "job_id": job.id,
            "run_id": run.id,
            "source_model_move_id": move.id,
            "worker_generation": approvals.OTHER_IDENTITY,
        }
        self.run_storage = RunStorage(self.provider, self.history)
        self.addCleanup(self.run_storage.close)
        self.monotonic_now = 100.0

    def event_rows(self):
        with self.run_storage.read("fixture_events") as phase:
            return phase.session.events.list_events()

    def approval_row(self, approval_id):
        with self.run_storage.read("fixture_approval") as phase:
            return phase.session.tool_approvals.get_by_id(approval_id)

    def move_rows(self):
        with self.run_storage.read("fixture_moves") as phase:
            return phase.session.runtime.list_moves_for_run(self.parents["run_id"])

    def create(self):
        with self.run_storage.write("fixture_prepare_approval") as phase:
            return phase.session.tool_approvals.create_prepared(
                scope=phase.scope,
                approval=self.prepared,
            )

    def approve(self, *, create=True):
        if create:
            self.create()
        candidate = self.prepared.transition(
            "approved",
            expected_revision=1,
            now=existing.NOW,
            presenter_decision_proof_digest=approvals.DIGEST,
        )
        with self.run_storage.write("fixture_approve") as phase:
            return phase.session.tool_approvals.compare_and_set(
                scope=phase.scope,
                expected=self.prepared,
                replacement=candidate,
                transitioned_at=existing.NOW,
            )

    def approve_via_presenter(self):
        self.create()
        key = b"k" * 32
        handoff = existing.base64.urlsafe_b64encode(b"h" * 32).rstrip(b"=").decode("ascii")
        origin, actor, authority = (
            "http://127.0.0.1:8766",
            "local.node.operator",
            "app_home:/tmp/tool-journal-fixture",
        )
        registry = existing.InMemoryWebShellPresenterRegistry(
            host_generation_id=self.parents["worker_generation"],
            shell_origin=origin,
            actor_id=actor,
            authority_scope=authority,
            handoff_code=handoff,
            utc_now=lambda: datetime.fromisoformat(existing.NOW),
            random_bytes=lambda count: key[:count],
            new_uuid=lambda: self.prepared.payload["presenter_session_id"],
        )
        self.addCleanup(registry.close)
        registry.redeem(
            bootstrap=existing.WebShellPresenterBootstrap(handoff_code=handoff),
            shell_origin=origin,
            actor_id=actor,
            authority_scope=authority,
            host_generation_id=self.parents["worker_generation"],
        )
        unsigned = {
            "schema_id": existing.TOOL_OPERATION_PRESENTER_PROOF_SCHEMA_ID,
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
            "issued_at": existing.NOW,
            "expires_at": existing.DEADLINE,
            "presenter_nonce": self.prepared.payload["nonce"],
        }
        mac = existing.hmac.digest(
            key,
            (existing.TOOL_OPERATION_PRESENTER_PROOF_SCHEMA_ID + "\0").encode("ascii")
            + existing.canonical_json_bytes(unsigned),
            "sha256",
        )
        proof = existing.ToolOperationPresenterProof(unsigned | {"mac": "hmac-sha256:" + mac.hex()})

        def decide(expected, replacement, now):
            with self.run_storage.write("fixture_presenter_decision") as phase:
                return phase.session.tool_approvals.compare_and_set(
                    scope=phase.scope,
                    expected=expected,
                    replacement=replacement,
                    transitioned_at=now,
                )

        return registry.apply_verified_tool_operation_proof(
            proof=proof,
            approval=self.prepared,
            host_generation_id=self.parents["worker_generation"],
            approval_cas=decide,
        )

    def next_proposal(self):
        with self.run_storage.write("fixture_next_proposal") as phase:
            scope = phase.scope
            runtime = phase.session.runtime_commands
            move = runtime.create_move_in_current_transaction(
                scope=scope,
                run_id=self.parents["run_id"],
                move_type="agent.run.model_inference.v1",
                payload={"schema_version": 1},
                actor_id="local.node.operator",
            )
            for state in (MoveState.RUNNING, MoveState.COMPLETED):
                runtime.transition_move_in_current_transaction(
                    scope=scope, move_id=move.id, state=state, actor_id="local.node.operator"
                )
        self.prepared = existing.ToolOperationApproval(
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

    def arrange(self):
        self.arrange_runtime()
        self.configure()

    def currentness(self, scope, approval, *, phase):
        self.run_storage.require_phase(phase, scope=scope)

    def new_journal(self, *, require_settlement_current=None):
        return FunctionToolInvocationJournal(
            storage=self.run_storage,
            expected_history=self.history,
            bindings=self.bindings,
            limits=self.limits,
            run_id=self.parents["run_id"],
            worker_generation=self.parents["worker_generation"],
            requirements=(self.requirement,),
            agent_use_scopes=(existing.tool_scope(self.bindings),),
            leaf_scopes=(
                (
                    self.prepared.payload["leaf_scope_schema_id"],
                    self.prepared.payload["leaf_scope_digest"],
                ),
            ),
            model_scope=existing.model_scope(self.bindings),
            require_current=self.currentness,
            require_settlement_current=require_settlement_current,
            utc_now=lambda: datetime.fromisoformat(existing.NOW),
            monotonic_now=lambda: self.monotonic_now,
        )

    def reserve(self):
        return self.journal.reserve(approval=self.approve(), arguments=existing.ARGUMENTS)

    def records(self):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            return reader.tool_invocations.list_for_run(self.parents["run_id"])


class SelectedJournalContract(SelectedJournalFixture):
    def test_admitted_commands_preserve_the_complete_durable_workflow(self):
        # This storage fixture supplies synthetic authority. Select the same
        # fixed writer used by the separately measured production coordinator.
        with patch.object(
            FunctionToolInvocationJournal, "_uses_selected_revalidation", return_value=True
        ):
            self.test_signed_approval_reservation_dispatch_settlement_and_restart()

    def test_admitted_reservation_failure_rolls_back_all_canonical_state(self):
        with patch.object(
            FunctionToolInvocationJournal, "_uses_selected_revalidation", return_value=True
        ):
            self.test_reservation_failure_rolls_back_approval_move_budget_and_events()

    def test_admitted_unknown_settlement_is_not_released_or_retried(self):
        with patch.object(
            FunctionToolInvocationJournal, "_uses_selected_revalidation", return_value=True
        ):
            self.test_unknown_settlement_keeps_one_fact_and_cannot_retry()

    def test_caught_fixed_command_failure_still_aborts_the_outer_writer(self):
        from branespace.kernel.ports.tools.invocation_commands import ToolInvocationSettleCommand

        self.arrange()
        seal = self.reserve()
        expected = self.journal.mark_dispatch_started(seal)
        before = self.event_rows()
        command = ToolInvocationSettleCommand.capture(
            self.history,
            expected,
            observation=self.observation(success=True),
            response_admission_digest=None,
            result_bytes=-1,
            settled_at=existing.NOW,
        )
        with (
            self.assertRaises(TransactionScopeError),
            self.run_storage.write("fixture_poisoned_settlement") as phase,
            self.assertRaises((ToolInvocationPersistenceError, ValueError)),
        ):
            phase.session.tool_invocations.apply_command(command, scope=phase.scope)
        self.assertEqual(self.event_rows(), before)
        self.assertEqual(self.records(), (expected,))

    def test_signed_approval_reservation_dispatch_settlement_and_restart(self):
        self.arrange()
        approved = self.approve_via_presenter()
        seal = self.journal.reserve(approval=approved, arguments=existing.ARGUMENTS)
        reserved = self.journal.inspect(seal)
        self.assertEqual(
            self.approval_row(approved.payload["approval_id"]).payload["state"], "consumed"
        )
        self.assertIsNone(reserved.dispatch)
        dispatched = self.journal.mark_dispatch_started(seal)
        self.assertEqual(dispatched.revision, 2)
        settled = self.journal.settle(
            seal, observation=self.observation(success=True), result_bytes=19
        )
        self.assertEqual(settled.revision, 3)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(
                reader.tool_invocations.get(reserved.reservation.payload["invocation_id"]), settled
            )
            self.assertEqual(
                reader.tool_invocations.list_for_run(self.parents["run_id"]), (settled,)
            )
            self.assertEqual(
                [m.state for m in reader.runtime.list_moves_for_run(self.parents["run_id"])],
                [MoveState.COMPLETED, MoveState.COMPLETED],
            )
            payloads = json.dumps(
                [to_json_compatible(event.payload) for event in reader.events.list_events()]
            )
            self.assertNotIn("private-request-marker", payloads)
            self.assertNotIn('"arguments"', payloads)

    def test_unknown_dispatch_survives_restart_without_replay_or_fabricated_settlement(self):
        self.arrange()
        seal = self.reserve()
        original = self.run_storage.write

        @contextmanager
        def lost_ack(owner, operation):
            with original(operation) as phase:
                yield phase
            raise TransactionCommitOutcomeUnknownError("synthetic lost acknowledgement")

        with (
            patch.object(RunStorage, "write", lost_ack),
            self.assertRaises(TransactionCommitOutcomeUnknownError),
        ):
            self.journal.mark_dispatch_started(seal, retry_storage_admission=True)
        (persisted,) = self.records()
        self.assertIsNotNone(persisted.dispatch)
        self.assertIsNone(persisted.settlement)
        self.assertEqual(persisted.move.state, MoveState.RUNNING)
        with self.assertRaises(ToolInvocationJournalError):
            self.journal.mark_dispatch_started(seal)
        with self.assertRaisesRegex(ToolInvocationJournalError, "absence_unproven"):
            self.journal.require_not_dispatched(seal)
        with self.assertRaises(ToolInvocationPersistenceError):
            self.journal.settle(seal, observation=self.observation(stage="dispatch"))
        self.assertEqual(self.records(), (persisted,))

    def test_unknown_reservation_consumes_one_approval_but_grants_no_live_seal(self):
        self.arrange()
        approved = self.approve()
        with (
            patch.object(self.journal, "_read_record", side_effect=RuntimeError("lost readback")),
            self.assertRaises(RuntimeError),
        ):
            self.journal.reserve(approval=approved, arguments=existing.ARGUMENTS)
        (persisted,) = self.records()
        self.assertIsNone(persisted.dispatch)
        self.assertEqual(
            self.approval_row(approved.payload["approval_id"]).payload["state"], "consumed"
        )
        with self.assertRaises(ToolInvocationJournalError):
            self.journal.reserve(approval=approved, arguments=existing.ARGUMENTS)
        self.assertEqual(self.records(), (persisted,))

    def test_unknown_settlement_keeps_one_fact_and_cannot_retry(self):
        self.arrange()
        seal = self.reserve()
        self.journal.mark_dispatch_started(seal)
        with (
            patch.object(self.journal, "_read_record", side_effect=RuntimeError("lost readback")),
            self.assertRaises(RuntimeError),
        ):
            self.journal.settle(seal, observation=self.observation(success=True), result_bytes=19)
        (persisted,) = self.records()
        self.assertEqual(persisted.settlement["settlement"], "succeeded")
        self.assertEqual(persisted.move.state, MoveState.COMPLETED)
        with self.assertRaises(ToolInvocationJournalError):
            self.journal.settle(seal, observation=self.observation(success=True), result_bytes=19)
        self.assertEqual(self.records(), (persisted,))

    def test_reservation_failure_rolls_back_approval_move_budget_and_events(self):
        self.arrange()
        approved = self.approve()
        before = tuple(self.event_rows())
        with self.run_storage.read("fixture_relation_adapter") as phase:
            relation_type = type(phase.session.tool_invocations._relations)
        with (
            patch.object(
                relation_type,
                "create_relation",
                side_effect=self.database_error("private database detail"),
            ),
            self.assertRaisesRegex(
                ToolInvocationPersistenceError, "^tool_invocation_persistence_unavailable$"
            ),
        ):
            self.journal.reserve(approval=approved, arguments=existing.ARGUMENTS)
        self.assertEqual(self.event_rows(), before)
        self.assertEqual(self.approval_row(approved.payload["approval_id"]), approved)
        self.assertEqual(len(self.move_rows()), 1)
        self.assertEqual(self.records(), ())

    def test_projection_failure_preserves_outer_writer_and_exact_retry(self):
        self.arrange()
        before = tuple(self.event_rows())
        with self.provider.session() as storage, storage.transaction() as scope:
            with (
                patch.object(
                    storage.tool_approvals,
                    "_insert_projection",
                    side_effect=self.database_error("private database detail"),
                ),
                self.assertRaisesRegex(
                    ToolApprovalPersistenceError, "^approval_persistence_unavailable$"
                ),
            ):
                storage.tool_approvals.create_prepared(scope=scope, approval=self.prepared)
            self.assertEqual(storage.events.list_events(), before)
            self.assertIsNone(storage.branes.get_brane(self.prepared.payload["approval_id"]))
            self.assertEqual(
                storage.tool_approvals.create_prepared(scope=scope, approval=self.prepared),
                self.prepared,
            )
        self.assertEqual(self.approval_row(self.prepared.payload["approval_id"]), self.prepared)

    def test_stale_approval_loses_without_additional_canonical_fact(self):
        self.arrange()
        self.create()
        with self.reopen().session() as other:
            stale = other.tool_approvals.get_by_id(self.prepared.payload["approval_id"])
            approved = self.approve(create=False)
            before = tuple(self.event_rows())
            with self.assertRaises(ToolApprovalCompareAndSetError), other.transaction() as scope:
                other.tool_approvals.compare_and_set(
                    scope=scope,
                    expected=stale,
                    replacement=stale.transition(
                        "invalidated", expected_revision=1, now=existing.NOW
                    ),
                    transitioned_at=existing.NOW,
                )
            self.assertEqual(other.tool_approvals.get_by_id(stale.payload["approval_id"]), approved)
        self.assertEqual(self.event_rows(), before)

    def test_foreign_scope_cannot_mutate_approval(self):
        self.arrange()
        with (
            self.reopen().session() as other,
            self.run_storage.write("fixture_foreign_scope") as phase,
            self.assertRaises(TransactionScopeError),
        ):
            other.tool_approvals.create_prepared(scope=phase.scope, approval=self.prepared)
        self.assertIsNone(self.approval_row(self.prepared.payload["approval_id"]))

    def test_foreign_history_is_rejected_at_construction_and_before_reservation(self):
        self.arrange()
        approved = self.approve()
        before = tuple(self.event_rows())
        self.history = replace(
            self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
        )
        with self.assertRaises(ToolInvocationJournalError):
            self.new_journal()
        # The retained journal pin, independently of the caller's authority callback.
        self.journal._history = self.history
        with self.assertRaises(ToolInvocationJournalError):
            self.journal.reserve(approval=approved, arguments=existing.ARGUMENTS)
        self.assertEqual(self.event_rows(), before)

    def test_changed_session_participant_cannot_mix_stores_under_one_writer(self):
        self.arrange()
        approved = self.approve()
        before = tuple(self.event_rows())
        original = self.run_storage.write

        @contextmanager
        def changed(owner, operation):
            with (
                self.reopen().session() as other,
                original(operation) as phase,
                patch.object(
                    phase.session,
                    "tool_invocations",
                    other.tool_invocations,
                ),
            ):
                yield phase

        with patch.object(RunStorage, "write", changed), self.assertRaises(TransactionScopeError):
            self.journal.reserve(approval=approved, arguments=existing.ARGUMENTS)
        self.assertEqual(self.event_rows(), before)
        self.assertEqual(self.records(), ())

    def test_call_budget_is_consumed_only_by_exact_atomic_reservation(self):
        self.arrange()
        self.configure(maximum_calls=1)
        seal = self.reserve()
        self.journal.settle(seal, observation=self.observation(stage="dispatch"))
        self.next_proposal()
        approved = self.approve()
        before = tuple(self.event_rows())
        with self.assertRaisesRegex(ToolInvocationPersistenceError, "budget_exhausted"):
            self.journal.reserve(approval=approved, arguments=existing.ARGUMENTS)
        self.assertEqual(self.event_rows(), before)
        self.assertEqual(self.approval_row(approved.payload["approval_id"]), approved)

    def test_deadline_cannot_be_extended_by_wall_clock_rollback(self):
        self.arrange()
        seal = self.reserve()
        self.monotonic_now += 180
        before = tuple(self.event_rows())
        with (
            patch.object(self.journal, "_now", return_value=existing.ISSUED),
            self.assertRaisesRegex(ToolInvocationJournalError, "deadline_expired"),
        ):
            self.journal.mark_dispatch_started(seal)
        self.assertEqual(self.event_rows(), before)
        self.assertIsNone(self.records()[0].dispatch)

    def test_run_writer_rejects_caught_approval_failure_and_later_retry(self):
        self.arrange()
        before = tuple(self.event_rows())
        with (
            self.assertRaises(TransactionScopeError),
            self.run_storage.write("fixture_partial_approval") as phase,
        ):
            store = phase.session.tool_approvals
            with (
                patch.object(
                    store,
                    "_insert_projection",
                    side_effect=self.database_error("synthetic failure"),
                ),
                self.assertRaises(ToolApprovalPersistenceError),
            ):
                store.create_prepared(scope=phase.scope, approval=self.prepared)
            store.create_prepared(scope=phase.scope, approval=self.prepared)
        self.assertEqual(tuple(self.event_rows()), before)
        self.assertIsNone(self.approval_row(self.prepared.payload["approval_id"]))

    def test_projection_rebuild_preserves_canonical_approval_without_new_authority(self):
        self.arrange()
        approved = self.approve()
        before = tuple(self.event_rows())
        with self.provider.session() as storage, storage.transaction():
            storage._connection.execute("DELETE FROM agent_tool_operation_approvals")
        with self.assertRaisesRegex(ToolApprovalPersistenceError, "projection_missing"):
            self.approval_row(approved.payload["approval_id"])
        with self.run_storage.write("fixture_rebuild") as phase:
            scope = phase.scope
            rebuilt = phase.session.tool_approvals.rebuild_projection(
                scope=scope, approval_id=approved.payload["approval_id"]
            )
        self.assertEqual(rebuilt, approved)
        self.assertEqual(self.event_rows(), before)
        self.assertEqual(len(self.move_rows()), 1)

    def test_corrupt_projection_does_not_replace_canonical_approval(self):
        self.arrange()
        approved = self.approve()
        before = tuple(self.event_rows())
        with self.provider.session() as storage, storage.transaction():
            storage._connection.execute(
                "UPDATE agent_tool_operation_approvals SET record_digest='sha256:" + "f" * 64 + "'"
            )
        with self.assertRaisesRegex(ToolApprovalPersistenceError, "projection_mismatch"):
            self.journal.reserve(approval=approved, arguments=existing.ARGUMENTS)
        self.assertEqual(self.event_rows(), before)
        self.assertEqual(len(self.move_rows()), 1)

    def test_remote_channel_record_rebuild_and_exact_source_event_are_metadata_only(self):
        from branespace.kernel.domain.governance.remote_channels import RemoteRouteBinding
        from branespace.kernel.domain.tools.agent.authority.approvals import (
            TOOL_REMOTE_OPERATION_APPROVAL_SCHEMA_ID,
            ToolOperationApproval,
        )

        self.arrange()
        route = RemoteRouteBinding(
            approvals.OTHER_IDENTITY,
            2,
            approvals.OTHER_IDENTITY,
            "channel.example",
            approvals.DIGEST,
            "private-account",
            "private-chat",
            "private-participant",
            approvals.OTHER_IDENTITY,
            "profile.example",
            approvals.DIGEST,
        )
        remote = ToolOperationApproval(
            self.prepared.payload
            | {
                "schema_id": TOOL_REMOTE_OPERATION_APPROVAL_SCHEMA_ID,
                "presenter_origin": "remote.channel",
                "remote_channel": route.approval_context(approvals.OTHER_IDENTITY),
            }
        )
        with self.run_storage.write("fixture_remote_prepare") as phase:
            phase.session.tool_approvals.create_prepared(scope=phase.scope, approval=remote)
        with self.run_storage.read("fixture_prepared_event") as phase:
            prepared_event = phase.session.tool_approvals.source_event_id(remote)
        approved = remote.transition(
            "approved",
            expected_revision=1,
            now=existing.NOW,
            presenter_decision_proof_digest=approvals.DIGEST,
        )
        with self.run_storage.write("fixture_remote_approve") as phase:
            phase.session.tool_approvals.compare_and_set(
                scope=phase.scope,
                expected=remote,
                replacement=approved,
                transitioned_at=existing.NOW,
            )
            approved_event = phase.session.tool_approvals.source_event_id(approved)
        self.assertNotEqual(prepared_event, approved_event)
        with self.run_storage.read("fixture_approved_event") as phase:
            self.assertEqual(
                phase.session.events.get_event(approved_event).actor_id, route.actor_id
            )
            with self.assertRaises(ToolApprovalCompareAndSetError):
                phase.session.tool_approvals.source_event_id(remote)
        before = self.event_rows()
        with self.provider.session() as storage, storage.transaction():
            storage._connection.execute("DELETE FROM agent_tool_operation_approvals")
        with (
            self.run_storage.read("fixture_missing_projection") as phase,
            self.assertRaisesRegex(ToolApprovalPersistenceError, "projection_missing"),
        ):
            phase.session.tool_approvals.source_event_id(approved)
        with self.run_storage.write("fixture_rebuild") as phase:
            scope = phase.scope
            rebuilt = phase.session.tool_approvals.rebuild_projection(
                scope=scope, approval_id=approved.payload["approval_id"]
            )
        self.assertEqual(rebuilt, approved)
        with self.run_storage.read("fixture_rebuilt_event") as phase:
            self.assertEqual(phase.session.tool_approvals.source_event_id(rebuilt), approved_event)
        self.assertEqual(self.event_rows(), before)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(
                storage.tool_approvals.get_by_id(approved.payload["approval_id"]), approved
            )
            self.assertEqual(storage.tool_invocations.list_for_run(self.parents["run_id"]), ())
        self.assertEqual(len(self.move_rows()), 1)


class SQLiteJournalTests(DispatchAdmissionChecks, SelectedJournalContract, unittest.TestCase):
    def setUp(self):
        import sqlite3

        self.database_error = sqlite3.OperationalError
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        initialize_selected_core(self.home)
        self.provider = self.reopen()

    def reopen(self):
        selected = select_core_storage(self.home)
        self.addCleanup(selected.close)
        return selected.conversation_storage()

    def test_logical_journal_releases_sessions_and_rejects_retained_phase(self):
        self.arrange()
        approved = self.approve()
        captured = []
        original = self.currentness

        def capture(scope, approval, *, phase):
            original(scope, approval, phase=phase)
            captured.append((phase, phase.session.tool_invocations))

        self.journal._require_current = capture
        seal = self.journal.reserve(approval=approved, arguments=existing.ARGUMENTS)
        self.assertEqual(self.provider.connection_owner.state().active, 0)
        self.assertFalse(hasattr(self.journal, "_store"))
        with self.run_storage.read("next_callback") as phase:
            self.assertIsNot(captured[0][0], phase)
            with self.assertRaises(TransactionScopeError):
                self.journal._require_storage(captured[0][0])
            with self.assertRaises(TransactionScopeError):
                captured[0][1].get(self.journal.inspect(seal).reservation.payload["invocation_id"])
        self.journal.mark_dispatch_started(seal)
        self.assertEqual(self.provider.connection_owner.state().active, 0)
        self.journal.settle(seal, observation=self.observation(success=True), result_bytes=19)
        self.assertEqual(self.provider.connection_owner.state().active, 0)

    def test_generic_journal_callback_uses_the_owned_writer(self):
        self.arrange()
        seal = self.reserve()
        original = self.currentness
        calls = []

        def custom(scope, approval, *, phase):
            self.assertIsNotNone(scope)
            self.assertIs(phase.session.transactions._storage_phase.scope, scope)
            calls.append(phase.operation)
            return original(scope, approval, phase=phase)

        self.journal._require_current = custom
        with patch.object(
            RunStorage,
            "_tool_revalidation_readback",
            side_effect=AssertionError("Generic acquired selected owner"),
        ):
            self.journal.revalidate(seal)
        self.assertEqual(calls, ["tool_revalidation"])

    def test_readback_keeps_writer_exclusion_and_independent_reader(self):
        self.arrange()
        started = Event()
        admitted = Event()

        def waiting():
            with self.provider.session() as session:
                started.set()
                with session.transaction():
                    admitted.set()

        with ThreadPoolExecutor(max_workers=1) as executor:
            with self.run_storage._tool_revalidation_readback() as phase:
                phase.require(scope=phase.scope)
                future = executor.submit(waiting)
                self.assertTrue(started.wait(2))
                self.assertFalse(admitted.wait(0.05))
                with self.provider.session(readonly=True) as reader, reader.read_snapshot():
                    self.assertEqual(
                        reader.runtime.get_run(self.parents["run_id"]).id, self.parents["run_id"]
                    )
            future.result(timeout=5)
        self.assertTrue(admitted.is_set())

    def test_readback_lifetime_thread_reentry_foreign_owner(self):
        self.arrange()
        with self.run_storage._tool_revalidation_readback() as phase:
            with (
                self.assertRaises(TransactionScopeError),
                self.run_storage._tool_revalidation_readback(),
            ):
                pass
            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(phase.require)
                with self.assertRaises(TransactionScopeError):
                    future.result(timeout=2)
            foreign = RunStorage(self.provider, self.history)
            try:
                with self.assertRaises(TransactionScopeError):
                    foreign.require_phase(phase)
            finally:
                foreign.close()
        with self.assertRaises(TransactionScopeError):
            phase.require()
        self.assertEqual(self.provider.connection_owner.state().active, 0)

    def test_exact_original_guard_rejects_class_instance_and_foreign_replacements(self):
        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            FunctionToolRunCurrentness,
        )
        from branespace.app.services.agents.tools.authority.admission import (
            FunctionToolRunAdmission,
        )
        from branespace.app.services.agents.tools.execution.operations import (
            FunctionToolInvocationJournal,
        )

        admission = object.__new__(FunctionToolRunAdmission)
        live = object.__new__(FunctionToolRunCurrentness)
        journal = object.__new__(FunctionToolInvocationJournal)
        history = object()
        storage = SimpleNamespace(history=history)
        binding = object()
        facts = object()
        journal._storage = admission._storage = live._storage = storage
        journal._history = admission._history = history
        journal._run_id = admission._run_id = "run"
        live._run = SimpleNamespace(id="run")
        journal._worker_generation = admission._worker_generation = "generation"
        admission._binding = live._binding = binding
        admission._execution_facts = live._execution_facts = facts

        def bind():
            admission._read_current_boundary = live.read_current_boundary
            admission._read_settlement_boundary = live.read_settlement_boundary
            journal._require_current = admission.require_current
            journal._require_settlement_current = admission.require_settlement_current

        bind()
        self.assertTrue(journal._uses_selected_revalidation(settlement=False))
        self.assertTrue(journal._uses_selected_revalidation(settlement=True))
        cases = (
            (
                FunctionToolRunAdmission,
                (
                    "require_current",
                    "require_settlement_current",
                    "_require_approval_current",
                    "_check",
                ),
            ),
            (
                FunctionToolRunCurrentness,
                (
                    "read_current_boundary",
                    "read_settlement_boundary",
                    "_boundary",
                    "_read_boundary",
                    "_read_composition",
                ),
            ),
        )
        for cls, names in cases:
            for name in names:
                with (
                    self.subTest(owner=cls.__name__, method=name),
                    patch.object(cls, name, lambda *args, **kwargs: None),
                ):
                    bind()
                    self.assertFalse(journal._uses_selected_revalidation(settlement=False))
                    self.assertFalse(journal._uses_selected_revalidation(settlement=True))
                bind()
        live._read_composition = lambda *args, **kwargs: None
        self.assertFalse(journal._uses_selected_revalidation(settlement=False))
        del live._read_composition
        admission._storage = SimpleNamespace(history=history)
        self.assertFalse(journal._uses_selected_revalidation(settlement=False))

    def _mutate_revalidation_readback(self, mode):
        self.arrange()
        inserted = []
        with (
            self.assertRaises(TransactionScopeError),
            self.run_storage._tool_revalidation_readback() as phase,
        ):
            connection = phase.session._connection
            if mode == "savepoint":
                connection.execute("SAVEPOINT mcp_guard")
            values = dict(
                event_type="fixture.mcp_readback_mutation",
                actor_id=None,
                source="fixture",
                payload={},
            )
            event = (
                phase.session.events.append_in_current_transaction(scope=phase.scope, **values)
                if mode == "owned"
                else phase.session.events.append(**values)
            )
            inserted.append(event.id)
            if mode == "savepoint":
                connection.execute("ROLLBACK TO SAVEPOINT mcp_guard")
                connection.execute("RELEASE SAVEPOINT mcp_guard")
            try:
                raise RuntimeError("caught callback failure")
            except RuntimeError:
                pass
        self.assertEqual(len(inserted), 1)
        with self.provider.session(readonly=True) as reader, reader.read_snapshot():
            self.assertIsNone(reader.events.get_event(inserted[0]))
        self.assertEqual(self.provider.connection_owner.state().active, 0)

    def test_readback_rejects_caught_raw_callback_write(self):
        self._mutate_revalidation_readback("raw")

    def test_readback_rejects_acknowledged_owned_callback_write(self):
        self._mutate_revalidation_readback("owned")

    def test_readback_rejects_rolledback_savepoint_write(self):
        self._mutate_revalidation_readback("savepoint")

    def test_readback_withholds_on_callback_exception_and_false_cleanup(self):
        self.arrange()
        seen = []
        with (
            self.assertRaisesRegex(RuntimeError, "callback"),
            self.run_storage._tool_revalidation_readback(),
        ):
            raise RuntimeError("callback")
        self.assertEqual(self.provider.connection_owner.state().active, 0)
        cls = type(self.provider)
        original = cls.phase_session

        @contextmanager
        def unconfirmed(provider, **kwargs):
            with original(provider, **kwargs) as owner:
                seen.append(owner._session)
                yield owner
            owner._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

        published = []
        with (
            patch.object(cls, "phase_session", unconfirmed),
            self.assertRaisesRegex(TransactionScopeError, "cleanup"),
        ):
            with self.run_storage._tool_revalidation_readback():
                pass
            published.append(True)
        self.assertEqual(published, [])
        self.assertEqual(len(seen), 1)
        self.assertEqual(self.provider.connection_owner.state().active, 0)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLJournalTests(SelectedJournalContract, unittest.TestCase):
    def setUp(self):
        from psycopg import Error

        self.database_error = Error
        native.PostgreSQLConversationStorageTests.setUp(self)
        self.addCleanup(drop_native_namespace, self.destination)

    reopen = native.PostgreSQLConversationStorageTests.reopen

    def test_actual_native_lineage_queries_use_their_identity_indexes(self):
        self.arrange()
        seal = self.reserve()
        record = self.journal.inspect(seal)
        with self.run_storage.read("fixture_index_plan") as phase:
            storage = phase.session
            connection = storage._connection
            queries = []

            class ReadRecorder:
                def __getattr__(self, name):
                    return getattr(connection, name)

                def execute(self, statement, parameters=()):
                    queries.append((statement, parameters))
                    return connection.execute(statement, parameters)

            connection.execute("SET LOCAL enable_seqscan = off")
            for store, operation, expected_index in (
                (
                    storage.tool_invocations,
                    lambda: storage.tool_invocations.get(
                        record.reservation.payload["invocation_id"]
                    ),
                    "agent_tool_invocation_event_lineage",
                ),
                (
                    storage.tool_approvals,
                    lambda: storage.tool_approvals.get_by_id(self.prepared.payload["approval_id"]),
                    "agent_tool_approval_event_lineage",
                ),
            ):
                queries.clear()
                with patch.object(store, "_connection", ReadRecorder()):
                    self.assertIsNotNone(operation())
                statement, parameters = queries[0]
                plan = connection.execute(
                    "EXPLAIN (FORMAT JSON) " + statement, parameters
                ).fetchone()
                self.assertIn(expected_index, json.dumps(plan))
