"""Real serial journal transactions; synthetic authority, no external effects."""

import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from threading import Event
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
    def test_admitted_reservation_failure_rolls_back_all_canonical_state(self):
        with patch.object(
            FunctionToolInvocationJournal, "_uses_selected_revalidation", return_value=True
        ):
            self.test_reservation_failure_rolls_back_approval_move_budget_and_events()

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
