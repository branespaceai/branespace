"""Invocation history reads preserve coherent receipts and fresh durable dependencies."""

import sqlite3
import unittest
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
    OAuthResourceUseUnavailable,
)
from branespace.data_layer.sqlite.agents.delegations.remembered_approvals import (
    RememberedToolApprovalUnavailable,
)
from branespace.data_layer.sqlite.agents.delegations.tool_invocations import (
    SQLiteToolInvocationStore,
    ToolInvocationPersistenceError,
)
from branespace.data_layer.sqlite.agents.delegations.tool_operation_approvals import (
    ToolApprovalPersistenceError,
)
from branespace.data_layer.sqlite.substrate.events import store as event_store
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_DISPATCH_EVENT,
    TOOL_INVOCATION_EVENT_SOURCE,
    tool_invocation_dispatch_fact,
)
from tests.integration.agents.function_tools.admission import test_invocation_journal as fixture
from tests.integration.agents.function_tools.admission import (
    test_typed_remembered_approval_store as remembered_fixture,
)


class ScopedGrantReadbackContract:
    """Exercise the same protected grant reads on the selected native store."""

    def test_grant_pair_rechecks_retained_heads_after_projection_only_mutation(self):
        from branespace.data_layer.common.transactions.fact_readers import FactComponents
        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.domain.governance.scoped_permissions import (
            scoped_authority_scope_digest,
        )
        from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        self.arrange_retained_runtime()
        grants = []
        with self.provider.session() as session:
            service = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session,
            )
            for name in ("fixture.model", "fixture.context"):
                payload = {"provider_id": name}
                grants.append(
                    service.grant(
                        caller_plugin_id="fixture.agent",
                        capability_name="model.infer",
                        risk_class=RiskClass.HIGH,
                        authority_scope_schema_id="fixture.grant.v1",
                        authority_scope=payload,
                        authority_scope_digest=scoped_authority_scope_digest(payload),
                        actor_id="fixture.operator",
                    ).to_grant()
                )
        grants.append(
            replace(
                grants[0],
                authority_scope_digest=scoped_authority_scope_digest(
                    {"provider_id": "fixture.absent"}
                ),
            )
        )
        acquired = []
        original = FactComponents.read

        def observe(owner, *args, **kwargs):
            rows = original(owner, *args, **kwargs)
            acquired.extend(row["record_role"] for row in rows)
            return rows

        results = []
        for label in ("cold", "warm"):
            with self.run_storage.read("fixture_grant_pair") as phase:
                self.assertIsNotNone(phase.session.scoped_permissions._retained_fact_binding)
                with self.assertRaises(ScopedPermissionGrantReadError):
                    phase.session.scoped_permissions.get_current_set_with_event_revisions(
                        grants=(grants[0], grants[0])
                    )
                acquired.clear()
                meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
                with (
                    patch.object(FactComponents, "read", observe),
                    meter.enabled(),
                    meter.measure(label),
                ):
                    results.append(
                        phase.session.scoped_permissions.get_current_set_with_event_revisions(
                            grants=tuple(grants),
                        )
                    )
                from dataclasses import asdict

                with meter.enabled(), meter.measure("individual"):
                    for grant, expected in zip(grants, results[-1], strict=True):
                        self.assertEqual(
                            phase.session.scoped_permissions.get_current_with_event_revision(
                                **asdict(grant)
                            ),
                            expected,
                        )
                report = meter.report()
                self.assertTrue(report["valid"])
                self.assertEqual(report["windows"][label]["product"]["execute"], 1)
                self.assertEqual(
                    report["windows"].get("individual", {}).get("product", {}).get("execute", 0), 0
                )
                self.assertEqual(results[-1][-1], (None, None))
                payloads = {"authority_grant_0_grant", "authority_grant_1_grant"}
                self.assertEqual(set(acquired) & payloads, payloads if label == "cold" else set())
        self.assertEqual(results[0], results[1])
        with (
            self.provider.phase_session(expected_history=self.run_storage.history) as owner,
            owner.admitted_read() as (session, _history),
        ):
            cursor = session.transactions._storage_phase.observation.cursor
        with (
            self.provider.phase_session(expected_history=self.run_storage.history) as owner,
            owner.admitted_read(runtime_hint=cursor) as (session, _history),
        ):
            heads = session.transactions._storage_phase.observation.grant_heads
            self.assertEqual({grant for grant, _ in heads}, set(grants[:2]))
            meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
            with meter.enabled(), meter.measure("selected_heads"):
                self.assertEqual(
                    session.scoped_permissions.get_current_set_with_event_revisions(
                        grants=tuple(grants[:2])
                    ),
                    results[0][:2],
                )
            self.assertFalse(
                any(
                    row["method"] == "execute" and not row["driver_internal"] for row in meter.calls
                )
            )
        with self.provider.session() as writer, writer.transaction():
            writer._connection.execute(
                "UPDATE scoped_permission_grants SET authority_scope_json=" + self.parameter,
                ('{"provider_id":"fixture.changed"}',),
            )
        with (
            self.provider.phase_session(expected_history=self.run_storage.history) as owner,
            owner.admitted_read(runtime_hint=cursor) as (session, _history),
            self.assertRaises(ScopedPermissionGrantReadError),
        ):
            session.scoped_permissions.get_current_set_with_event_revisions(
                grants=tuple(grants[:2])
            )
        with (
            self.assertRaises(ScopedPermissionGrantReadError),
            self.run_storage.read("fixture_changed_grants") as phase,
        ):
            phase.session.scoped_permissions.get_current_set_with_event_revisions(
                grants=tuple(grants)
            )


class ToolInvocationHistoryReuseTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.ToolInvocationJournalTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.seal = self.f.reserve()
        self.record = self.f.journal.inspect(self.seal)
        self.identity = self.record.reservation.payload["invocation_id"]
        self.store = SQLiteToolInvocationStore(self.f.connection, transactions=self.f.transactions)

    def test_each_history_read_owns_a_fresh_snapshot_and_one_combined_receipt(self):
        observations = []
        records = []
        for _ in range(2):
            statements = []
            self.f.connection.set_trace_callback(statements.append)
            try:
                records.append(self.store.get(self.identity))
            finally:
                self.f.connection.set_trace_callback(None)
            self.assertEqual(statements[0], "BEGIN")
            self.assertEqual(statements[-1], "ROLLBACK")
            receipts = [sql for sql in statements if "inv_read_invocation AS (" in sql]
            self.assertEqual(len(receipts), 1)
            observations.append(receipts[0])
        self.assertEqual(records[0], records[1])
        self.assertIsNot(records[0], records[1])
        self.assertEqual(observations[0], observations[1])
        self.assertFalse(self.f.connection.in_transaction)

    def test_dispatch_and_settlement_are_fresh_and_mutations_do_not_use_reuse(self):
        self.assertEqual(self.store.get(self.identity).revision, 1)
        self.f.journal.mark_dispatch_started(self.seal)
        self.assertEqual(self.store.get(self.identity).revision, 2)
        self.f.journal.settle(
            self.seal, observation=self.f.observation(success=True), result_bytes=0
        )
        result = self.store.get(self.identity)
        self.assertEqual(result.revision, 3)
        self.assertEqual(result.settlement["settlement"], "succeeded")
        self.assertIs(result.move.state, MoveState.COMPLETED)

    def test_invalid_identity_keeps_the_closed_persistence_error(self):
        with self.assertRaises(ToolInvocationPersistenceError):
            self.store.get("not-a-correlation-id")

    def test_actual_lineage_read_uses_its_existing_identity_index(self):
        reads = []
        self.f.connection.set_trace_callback(reads.append)
        try:
            self.assertEqual(self.store.get(self.identity), self.record)
        finally:
            self.f.connection.set_trace_callback(None)
        (sql,) = [sql for sql in reads if "inv_read_invocation AS (" in sql]
        plan = self.f.connection.execute("EXPLAIN QUERY PLAN " + sql).fetchall()
        self.assertTrue(
            any("agent_tool_invocation_event_lineage" in row["detail"] for row in plan),
            [row["detail"] for row in plan],
        )

    def test_malformed_canonical_lineage_is_not_hidden(self):
        self.store.get(self.identity)
        malformed = dict(
            tool_invocation_dispatch_fact(self.record.reservation, dispatched_at=fixture.NOW)
        )
        malformed["dispatched_at"] = "invalid-timestamp"
        # Simulate damaged canonical history beyond the normal append-time guard.
        with (
            patch.object(event_store, "project_resource_event", return_value=None),
            self.f.transactions.transaction(),
        ):
            self.f.events.append(
                event_type=TOOL_INVOCATION_DISPATCH_EVENT,
                source=TOOL_INVOCATION_EVENT_SOURCE,
                actor_id=self.record.reservation.approval.actor_id,
                payload=malformed,
            )
        with self.assertRaises(ToolInvocationPersistenceError):
            self.store.get(self.identity)

    def test_normal_append_rejects_malformed_and_duplicate_dispatch(self):
        malformed = dict(
            tool_invocation_dispatch_fact(self.record.reservation, dispatched_at=fixture.NOW)
        )
        malformed["dispatched_at"] = "invalid-timestamp"
        with self.assertRaises(OAuthResourceUseUnavailable), self.f.transactions.transaction():
            self.f.events.append(
                event_type=TOOL_INVOCATION_DISPATCH_EVENT,
                source=TOOL_INVOCATION_EVENT_SOURCE,
                actor_id=self.record.reservation.approval.actor_id,
                payload=malformed,
            )
        self.assertEqual(self.store.get(self.identity), self.record)
        dispatched = self.f.journal.mark_dispatch_started(self.seal)
        with self.assertRaises(OAuthResourceUseUnavailable), self.f.transactions.transaction():
            self.f.events.append(
                event_type=TOOL_INVOCATION_DISPATCH_EVENT,
                source=TOOL_INVOCATION_EVENT_SOURCE,
                actor_id=self.record.reservation.approval.actor_id,
                payload=dispatched.dispatch,
            )
        self.assertEqual(self.store.get(self.identity), dispatched)

    def test_rolled_back_warm_dispatch_is_not_reused(self):
        self.assertEqual(self.store.get(self.identity).revision, 1)
        with (
            self.assertRaisesRegex(RuntimeError, "fixture rollback"),
            self.f.transactions.transaction() as scope,
        ):
            self.store.mark_dispatch_started(
                scope=scope, expected=self.record, dispatched_at=fixture.NOW
            )
            self.assertEqual(self.store.get(self.identity).revision, 2)
            raise RuntimeError("fixture rollback")
        self.assertEqual(self.store.get(self.identity).revision, 1)

    def test_same_identity_in_another_database_renews_all_its_rows(self):
        self.store.get(self.identity)
        with closing(sqlite3.connect(self.f.home / "copy.sqlite3", isolation_level=None)) as other:
            other.row_factory = sqlite3.Row
            self.f.connection.backup(other)
            other.execute(
                "UPDATE agent_tool_operation_approvals SET record_digest = ? WHERE approval_id = ?",
                ("sha256:" + "e" * 64, self.f.prepared.payload["approval_id"]),
            )
            store = SQLiteToolInvocationStore(other, transactions=SQLiteUnitOfWork(other))
            with self.assertRaises(ToolApprovalPersistenceError):
                store.get(self.identity)
        self.assertEqual(self.store.get(self.identity), self.record)

    def test_changed_consumed_approval_projection_is_not_hidden(self):
        self.store.get(self.identity)
        self.f.connection.execute(
            "UPDATE agent_tool_operation_approvals SET record_digest = ? WHERE approval_id = ?",
            ("sha256:" + "f" * 64, self.f.prepared.payload["approval_id"]),
        )
        with self.assertRaises(ToolApprovalPersistenceError):
            self.store.get(self.identity)

    def test_changed_move_state_is_not_hidden(self):
        self.store.get(self.identity)
        self.f.connection.execute(
            "UPDATE moves SET state = 'completed' WHERE id = ?", (self.record.move.id,)
        )
        with self.assertRaises(ToolInvocationPersistenceError):
            self.store.get(self.identity)

    def test_missing_causal_relation_is_not_hidden(self):
        self.store.get(self.identity)
        self.f.connection.execute(
            "DELETE FROM relation_participants WHERE relation_id = ?", (self.identity,)
        )
        with self.assertRaises(ToolInvocationPersistenceError):
            self.store.get(self.identity)

    def test_duplicate_canonical_lineage_is_not_hidden(self):
        dispatched = self.f.journal.mark_dispatch_started(self.seal)
        self.store.get(self.identity)
        # Simulate damaged canonical history beyond the normal append-time guard.
        with (
            patch.object(event_store, "project_resource_event", return_value=None),
            self.f.transactions.transaction(),
        ):
            self.f.events.append(
                event_type=TOOL_INVOCATION_DISPATCH_EVENT,
                source=TOOL_INVOCATION_EVENT_SOURCE,
                actor_id=self.record.reservation.approval.actor_id,
                payload=dispatched.dispatch,
            )
        with self.assertRaises(ToolInvocationPersistenceError):
            self.store.get(self.identity)

    def test_returned_graph_cannot_mutate_retained_history(self):
        first = self.store.get(self.identity)
        object.__setattr__(first.move, "state", MoveState.COMPLETED)
        object.__setattr__(first, "dispatch", {"private_fixture": "changed"})
        second = self.store.get(self.identity)
        self.assertIs(second.move.state, MoveState.RUNNING)
        self.assertIsNone(second.dispatch)
        object.__setattr__(second.reservation, "payload", {})
        self.assertEqual(self.store.get(self.identity), self.record)

    def test_custom_nested_reader_falls_back_without_being_replaced(self):
        self.store.get(self.identity)
        original = self.store._approvals.get_by_id
        calls = []

        def read(approval_id):
            calls.append(approval_id)
            return original(approval_id)

        self.store._approvals = SimpleNamespace(get_by_id=read)
        self.assertEqual(self.store.get(self.identity), self.record)
        self.assertEqual(self.store.get(self.identity), self.record)
        self.assertEqual(calls, [self.f.prepared.payload["approval_id"]] * 2)

    def test_custom_connection_falls_back_and_existing_writer_remains_owned(self):
        class CustomConnection(sqlite3.Connection):
            pass

        original = SQLiteToolInvocationStore._read
        reconstructions = []

        def reconstruct(store, identity, **kwargs):
            reconstructions.append(identity)
            return original(store, identity, **kwargs)

        with closing(
            sqlite3.connect(self.f.path, isolation_level=None, factory=CustomConnection)
        ) as database:
            database.row_factory = sqlite3.Row
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteToolInvocationStore(database, transactions=transactions)
            with patch.object(SQLiteToolInvocationStore, "_read", reconstruct):
                self.assertEqual(store.get(self.identity), self.record)
                self.assertEqual(store.get(self.identity), self.record)
            self.assertEqual(reconstructions, [self.identity] * 2)
        with self.f.transactions.transaction():
            self.assertEqual(self.store.get(self.identity), self.record)
            self.assertTrue(self.f.connection.in_transaction)
        self.assertFalse(self.f.connection.in_transaction)


class DerivedToolInvocationHistoryReuseTests(unittest.TestCase):
    def test_remembered_approval_brane_is_a_fresh_dependency(self):
        builder = remembered_fixture.TypedRememberedApprovalStoreTests()
        self.addCleanup(builder.doCleanups)
        f, _ = builder.configure()
        consent = builder.first_consent(f)
        approved = builder.next_derived(f, consent)
        seal = f.journal.reserve(approval=approved, arguments=fixture.ARGUMENTS)
        record = f.journal.inspect(seal)
        store = SQLiteToolInvocationStore(f.connection, transactions=f.transactions)
        identity = record.reservation.payload["invocation_id"]
        self.assertEqual(store.get(identity), record)
        self.assertEqual(store.get(identity), record)
        f.connection.execute("DELETE FROM branes WHERE id = ?", (consent.payload["consent_id"],))
        with self.assertRaises(RememberedToolApprovalUnavailable):
            store.get(identity)


class SelectedInvocationReceiptTests(unittest.TestCase):
    """Use the selected storage composition exercised by the production journal."""

    def setUp(self):
        from branespace.data_layer.sqlite.database.manager import (
            connect_existing_database,
            database_path,
        )
        from tests.integration.agents.function_tools.storage.test_journal import SQLiteJournalTests

        self.owner = SQLiteJournalTests()
        self.owner.setUp()
        self.addCleanup(self.owner.doCleanups)
        self.owner.arrange()
        self.seal = self.owner.reserve()
        self.record = self.owner.journal.inspect(self.seal)
        self.identity = self.record.reservation.payload["invocation_id"]
        self.connection = connect_existing_database(database_path(self.owner.home))
        self.addCleanup(self.connection.close)
        self.store = SQLiteToolInvocationStore(
            self.connection, transactions=SQLiteUnitOfWork(self.connection)
        )

    def test_native_receipt_acquires_lineage_and_all_dependencies_in_one_read(self):
        statements = []
        self.connection.set_trace_callback(statements.append)
        try:
            self.assertEqual(self.store.get(self.identity), self.record)
        finally:
            self.connection.set_trace_callback(None)
        reads = [sql for sql in statements if sql.lstrip().startswith(("SELECT", "WITH"))]
        self.assertEqual(len(reads), 1)

    def test_dispatch_reads_its_canonical_prefix_and_live_parents_together(self):
        from branespace.data_layer.common.agent_custody.tool_invocations import readback_set

        reads = []
        acquire = readback_set._acquire_rows

        def observe(connection, parts, **options):
            rows = acquire(connection, parts, **options)
            reads.append({row["record_role"] for row in rows})
            return rows

        with patch.object(readback_set, "_acquire_rows", observe):
            dispatched = self.owner.journal.mark_dispatch_started(self.seal)
        self.assertEqual(self.store.get(self.identity), dispatched)
        self.assertEqual(len([roles for roles in reads if "ir_live_parent" in roles]), 1)
        self.assertTrue(
            any(
                {"ir_live_parent", "inv_read_invocation", "inv_read_approval"} <= roles
                for roles in reads
            )
        )

    def test_caught_projection_failure_cannot_commit_a_fixed_dispatch_prefix(self):
        from branespace.data_layer.sqlite.substrate.events import store as events
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError
        from branespace.kernel.ports.tools.invocation_commands import ToolInvocationDispatchCommand

        before = self.owner.event_rows()
        command = ToolInvocationDispatchCommand.capture(
            self.owner.history,
            self.record,
            dispatched_at=self.record.reservation.payload["issued_at"],
        )
        original_project, original_append = (
            events.project_resource_event,
            events.SQLiteEventStore.append,
        )
        captured = []

        def project(connection, event, **options):
            original_project(connection, event, **options)
            if event.event_type == TOOL_INVOCATION_DISPATCH_EVENT:
                captured.append(event)
                raise RuntimeError("fixture failed after projecting canonical append")

        def swallow(owner, **values):
            try:
                return original_append(owner, **values)
            except RuntimeError:
                return captured[-1]

        with (
            patch.object(events, "project_resource_event", project),
            patch.object(events.SQLiteEventStore, "append", swallow),
            self.assertRaises(TransactionScopeError),
            self.owner.run_storage.write("fixture_caught_projection") as phase,
            self.assertRaises(TransactionScopeError),
        ):
            phase.session.tool_invocations.apply_command(command, scope=phase.scope)
        self.assertEqual(len(captured), 1)
        self.assertEqual(self.owner.event_rows(), before)
        self.assertEqual(self.store.get(self.identity), self.record)

    def test_joint_receipt_rejects_an_extra_causal_participant(self):
        event = self.owner.event_rows()[0]
        self.connection.execute(
            "INSERT INTO relation_participants(relation_id,role,target_type,target_id,position) "
            "VALUES(?, 'extra', 'event', ?, 7)",
            (self.identity, event.id),
        )
        with self.assertRaises(ToolInvocationPersistenceError):
            self.store.get(self.identity)

    def test_joint_receipt_rejects_each_changed_dependency(self):
        changes = (
            (
                "UPDATE agent_tool_operation_approvals SET record_digest=? WHERE approval_id=?",
                ("sha256:" + "f" * 64, self.record.reservation.approval.payload["approval_id"]),
            ),
            ("UPDATE moves SET state='completed' WHERE id=?", (self.record.move.id,)),
            ("DELETE FROM relation_participants WHERE relation_id=?", (self.identity,)),
            (
                "UPDATE branes SET brane_type='fixture.changed' WHERE id=?",
                (self.record.reservation.approval.payload["approval_id"],),
            ),
        )
        for sql, parameters in changes:
            with self.subTest(sql=sql):
                self.connection.execute("SAVEPOINT corrupt_receipt")
                try:
                    self.connection.execute(sql, parameters)
                    with self.assertRaises(
                        (ToolInvocationPersistenceError, ToolApprovalPersistenceError)
                    ):
                        self.store.get(self.identity)
                finally:
                    self.connection.execute("ROLLBACK TO SAVEPOINT corrupt_receipt")
                    self.connection.execute("RELEASE SAVEPOINT corrupt_receipt")
                self.assertEqual(self.store.get(self.identity), self.record)

    def test_joint_receipt_preserves_a_custom_approval_reader(self):
        original, calls = self.store._approvals.get_by_id, []

        def read(identity):
            calls.append(identity)
            return original(identity)

        self.store._approvals = SimpleNamespace(get_by_id=read)
        self.assertEqual(self.store.get(self.identity), self.record)
        self.assertEqual(calls, [self.record.reservation.approval.payload["approval_id"]])


class PendingReviewRawInputsTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.ToolInvocationJournalTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def test_ordinary_review_reads_one_prefix_and_one_set_for_all_prior_calls(self):
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        for prior in range(3):
            with self.subTest(prior=prior), self.f.run_storage.read("fixture.ordinal") as phase:
                meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
                with meter.enabled(), meter.measure("ordinal"):
                    self.assertEqual(self.available(phase.session.tool_invocations), prior + 1)
                self.assertEqual(
                    meter.report()["windows"]["ordinal"]["product"]["execute"], 1 + bool(prior)
                )
            if prior < 2:
                seal = self.f.reserve()
                self.f.journal.mark_dispatch_started(seal)
                self.f.journal.settle(
                    seal, observation=self.f.observation(success=True), result_bytes=0
                )
                self.f.next_proposal()

    def test_proposal_history_and_grants_share_one_query_and_decode_in_order(self):
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (
            self.f.run_storage.read("fixture.pending.combined") as phase,
            self.inputs(phase) as inputs,
            meter.enabled(),
            meter.measure("pending"),
        ):
            self.assertEqual(self.available(phase.session.tool_invocations), 1)
            rows = phase.session.scoped_permissions.get_current_set_with_event_revisions(
                grants=inputs.grants
            )
            self.assertEqual(rows, ((None, None),))
            self.assertEqual(self.available(phase.session.tool_invocations), 1)
        self.assertEqual(meter.report()["windows"]["pending"]["product"]["execute"], 1)

    @contextmanager
    def inputs(self, phase, *, grants=None):
        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant

        if grants is None:
            grants = (
                ScopedPermissionGrant(
                    "fixture.agent",
                    "model.infer",
                    RiskClass.HIGH,
                    "fixture.pending.v1",
                    "sha256:" + "0" * 64,
                ),
            )
        cursor = phase.session.transactions._storage_phase.observation.cursor
        with phase.session.pending_tool_approval_inputs(
            scope=phase.scope,
            job_id=self.f.parents["job_id"],
            run_id=self.f.parents["run_id"],
            profile_cursor=cursor,
            runtime_cursor=cursor,
            grants=grants,
        ) as inputs:
            yield inputs

    def available(self, store):
        value = self.f.prepared.payload
        return store.available_call_ordinal(
            **{
                name: value[name]
                for name in (
                    "job_id",
                    "run_id",
                    "worker_generation",
                    "source_model_move_id",
                    "proposal_id",
                )
            },
            binding_digest=self.f.bindings.bindings[0].digest,
            limits=self.f.limits,
            argument_bytes=len(fixture.canonical_json_bytes(fixture.ARGUMENTS)),
            result_limit_bytes=65_536,
        )

    def test_unsettled_history_refuses_before_malformed_later_parent(self):
        self.f.reserve()
        # Valid SQL JSON can still violate the original duplicate-key decoder.
        # The earlier unsettled invocation must remain the first refusal.
        self.f.connection.execute(
            "UPDATE jobs SET payload_json=? WHERE id=?",
            ('{"duplicate":1,"duplicate":2}', self.f.parents["job_id"]),
        )
        expected = "tool_run_budget_binding_changed"
        with self.assertRaisesRegex(ToolInvocationPersistenceError, expected):
            self.f.available_call_ordinal()
        with (
            self.assertRaisesRegex(ToolInvocationPersistenceError, expected),
            self.f.run_storage.write("fixture.pending.history") as phase,
            self.inputs(phase) as inputs,
        ):
            self.assertIsNotNone(inputs)
            self.available(phase.session.tool_invocations)

    def test_complete_model_prefix_is_not_truncated_at_the_raw_page_size(self):
        from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval

        with self.f.transactions.transaction() as scope:
            for _ in range(65):
                move = self.f.runtime.create_move_in_current_transaction(
                    scope=scope,
                    run_id=self.f.parents["run_id"],
                    move_type="agent.run.model_inference.v1",
                    payload={"schema_version": 1},
                    actor_id="fixture.operator",
                )
                for state in (MoveState.RUNNING, MoveState.COMPLETED):
                    self.f.runtime.transition_move_in_current_transaction(
                        scope=scope,
                        move_id=move.id,
                        state=state,
                        actor_id="fixture.operator",
                    )
        self.f.prepared = ToolOperationApproval(
            self.f.prepared.payload | {"source_model_move_id": move.id}
        )
        expected = self.f.available_call_ordinal()
        with (
            self.f.run_storage.write("fixture.pending.long_prefix") as phase,
            self.inputs(phase) as inputs,
        ):
            self.assertIsNotNone(inputs)
            self.assertEqual(self.available(phase.session.tool_invocations), expected)
            self.assertEqual(len(inputs.history.moves()), 66)

    def test_first_grant_refusal_does_not_decode_a_later_malformed_grant(self):
        from dataclasses import asdict

        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.domain.governance.scoped_permissions import (
            ScopedPermissionGrantStatus,
            scoped_authority_scope_digest,
        )
        from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )

        grants = []
        with self.f.provider.session() as writer:
            service = ScopedPermissionGrantService(
                grants=writer.scoped_permissions,
                events=writer.events,
                transactions=writer,
            )
            for name in ("first", "later"):
                payload = {"fixture": name}
                grants.append(
                    service.grant(
                        caller_plugin_id="fixture.agent",
                        capability_name="model.infer",
                        risk_class=RiskClass.HIGH,
                        authority_scope_schema_id="fixture.pending.v1",
                        authority_scope=payload,
                        authority_scope_digest=scoped_authority_scope_digest(payload),
                        actor_id="fixture.operator",
                    ).to_grant()
                )
            service.revoke(**asdict(grants[0]), actor_id="fixture.operator")
        self.f.connection.execute(
            "UPDATE scoped_permission_grants SET authority_scope_json=? WHERE authority_scope_digest=?",
            ('{"duplicate":1,"duplicate":2}', grants[1].authority_scope_digest),
        )
        with (
            self.f.run_storage.write("fixture.pending.first_grant") as phase,
            self.inputs(
                phase,
                grants=tuple(grants),
            ) as inputs,
        ):
            self.assertIsNotNone(inputs)
            ((record, _),) = phase.session.scoped_permissions.get_current_set_with_event_revisions(
                grants=(grants[0],)
            )
            self.assertIs(record.status, ScopedPermissionGrantStatus.REVOKED)
        with (
            self.assertRaises(ScopedPermissionGrantReadError),
            self.f.run_storage.write("fixture.pending.later_grant") as phase,
            self.inputs(phase, grants=tuple(grants)) as inputs,
        ):
            self.assertIsNotNone(inputs)
            phase.session.scoped_permissions.get_current_set_with_event_revisions(
                grants=(grants[1],)
            )

    def test_savepoint_rollback_cannot_release_pending_inputs(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        before = self.f.events.list_events()
        with (
            self.assertRaises(TransactionScopeError),
            self.f.run_storage.write("fixture.pending.mutation") as phase,
            self.inputs(phase) as inputs,
        ):
            self.assertIsNotNone(inputs)
            self.assertEqual(self.available(phase.session.tool_invocations), 1)
            phase.session._connection.execute("SAVEPOINT pending_mutation")
            phase.session.events.append(
                event_type="fixture.pending", source="fixture", payload={}, actor_id=None
            )
            phase.session._connection.execute("ROLLBACK TO pending_mutation")
            phase.session._connection.execute("RELEASE pending_mutation")
        self.assertEqual(self.f.events.list_events(), before)
        with self.assertRaises(TransactionScopeError):
            inputs.require()

    def test_raw_runtime_keeps_original_canonical_command_ownership(self):
        from branespace.data_layer.common.transactions.canonical_commands import (
            ObservedRuntimeCommands,
        )
        from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore

        with self.f.run_storage.write("fixture.raw_runtime") as phase:
            raw = SQLiteRuntimeStore(phase.session._connection)
            self.assertFalse(hasattr(raw, "_transactions"))
            commands = ObservedRuntimeCommands(
                runtime=raw,
                events=phase.session.events,
                transactions=phase.session.transactions,
            )
            job = commands.create_job_in_current_transaction(
                scope=phase.scope,
                job_type="fixture.pending",
                payload={},
                actor_id="fixture.operator",
            )
            self.assertEqual(raw.get_job(job.id), job)

    def test_custom_snapshot_callback_keeps_ordinary_refusal_before_fact_acquisition(self):
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangesUnavailable,
        )

        calls = []

        def refused():
            calls.append(True)
            raise ValueError("fixture snapshot refused")

        with (
            self.assertRaises(ProfilePreparationChangesUnavailable),
            self.f.run_storage.write("fixture.pending.custom_snapshot") as phase,
        ):
            phase.session.preparation_changes._is_snapshot_active = refused
            with self.inputs(phase) as inputs:
                self.assertIsNone(inputs)
                self.assertEqual(calls, [])
                phase.session.preparation_changes.read(scope=phase.scope)
        self.assertEqual(calls, [True])

    def test_foreign_runtime_reader_declines_before_any_raw_input(self):
        from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore

        connection = sqlite3.connect(":memory:")
        foreign = SQLiteRuntimeStore(connection)
        connection.close()
        with (
            self.assertRaises(ToolInvocationPersistenceError),
            self.f.run_storage.write("fixture.pending.foreign") as phase,
        ):
            store = phase.session.tool_invocations
            store._runtime.list_moves_for_run = foreign.list_moves_for_run
            with self.inputs(phase) as inputs:
                self.assertIsNone(inputs)
                self.available(store)

    def test_later_phase_does_not_reuse_an_earlier_parent(self):
        from branespace.kernel.domain.extensions.runtime import JobState

        with (
            self.f.run_storage.write("fixture.pending.before") as phase,
            self.inputs(phase) as inputs,
        ):
            self.assertIsNotNone(inputs)
            self.assertEqual(self.available(phase.session.tool_invocations), 1)
        with self.f.transactions.transaction() as scope:
            self.f.runtime.transition_job_in_current_transaction(
                scope=scope,
                job_id=self.f.parents["job_id"],
                state=JobState.CANCELLED,
                actor_id="fixture.operator",
            )
        with (
            self.assertRaisesRegex(
                ToolInvocationPersistenceError, "tool_invocation_parent_not_live"
            ),
            self.f.run_storage.write("fixture.pending.after") as phase,
            self.inputs(phase) as inputs,
        ):
            self.assertIsNotNone(inputs)
            self.available(phase.session.tool_invocations)
