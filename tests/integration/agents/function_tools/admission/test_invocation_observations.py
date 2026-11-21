"""Invocation-local parent and catalog observation custody and invalidation."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Event, get_ident
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.currentness import (
    FunctionToolRunCurrentness,
)
from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
    invocation_parent_rows,
)
from branespace.app.services.agents.tools.authority.binding_observation import (
    _BindingObservationTransfer,
    binding_observation_transfer,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnAttachment
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.ports.tools.currentness import FunctionToolInvocationCurrentnessRequest
from branespace.kernel.ports.tools.invocations import ToolInvocationPersistenceError
from tests.integration.agents.function_tools.storage import test_currentness as currentness_fixture
from tests.integration.agents.function_tools.storage import test_journal as journal_fixture


class _RollbackFixture(Exception):
    pass


class InvocationReadbackContract(journal_fixture.SelectedJournalFixture):
    def test_direct_approval_read_is_one_query_and_custom_readers_keep_dispatch(self):
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        self.arrange()
        approved = self.approve()
        identity = approved.payload["approval_id"]
        with self.run_storage.write("fixture_direct_approval") as phase:
            store = phase.session.tool_approvals
            meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
            with meter.enabled(), meter.measure("approval"):
                self.assertEqual(store.get_by_id(identity), approved)
            self.assertTrue(meter.report()["valid"])
            self.assertEqual(meter.report()["windows"]["approval"]["product"]["execute"], 1)
            self.assertIsNone(store.get_by_id(str(uuid4())))
            for owner, name in ((store, "_lineage"), (store._branes, "get_brane")):
                with self.subTest(method=name), patch.object(owner, name, wraps=getattr(owner, name)) as reader:
                    self.assertEqual(store.get_by_id(identity), approved)
                    reader.assert_called_once_with(identity)

    def test_direct_approval_read_rejects_fresh_projection_and_brane_drift(self):
        from branespace.kernel.ports.tools.approvals import ToolApprovalPersistenceError

        self.arrange()
        approved = self.approve()
        identity = approved.payload["approval_id"]
        wrong_source = self.event_rows()[0].id
        for table, key, field, value in (
            ("agent_tool_operation_approvals", "approval_id", "record_digest", "sha256:" + "a" * 64),
            ("branes", "id", "source_event_id", wrong_source),
        ):
            with (self.subTest(table=table), self.provider.session() as session,
                  self.assertRaises(_RollbackFixture), session.transaction()):
                session._connection.execute(
                    f"UPDATE {table} SET {field}={self.parameter} WHERE {key}={self.parameter}",
                    (value, identity),
                )
                with self.assertRaises(ToolApprovalPersistenceError):
                    session.tool_approvals.get_by_id(identity)
                raise _RollbackFixture
        self.assertEqual(self.approval_row(identity), approved)

    def arrange_retained_runtime(self):
        self.arrange_runtime()

    def test_grant_pair_rechecks_retained_heads_after_projection_only_mutation(self):
        from branespace.data_layer.transactions.fact_readers import FactComponents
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
                grants=session.scoped_permissions, events=session.events, transactions=session,
            )
            for name in ("fixture.model", "fixture.context"):
                payload = {"provider_id": name}
                grants.append(service.grant(
                    caller_plugin_id="fixture.agent", capability_name="model.infer",
                    risk_class=RiskClass.HIGH, authority_scope_schema_id="fixture.grant.v1",
                    authority_scope=payload, authority_scope_digest=scoped_authority_scope_digest(payload),
                    actor_id="fixture.operator",
                ).to_grant())
        grants.append(replace(grants[0], authority_scope_digest=scoped_authority_scope_digest(
            {"provider_id": "fixture.absent"})))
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
                        grants=(grants[0], grants[0]))
                acquired.clear()
                meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
                with patch.object(FactComponents, "read", observe), meter.enabled(), meter.measure(label):
                    results.append(phase.session.scoped_permissions.get_current_set_with_event_revisions(
                        grants=tuple(grants),
                    ))
                from dataclasses import asdict

                with meter.enabled(), meter.measure("individual"):
                    for grant, expected in zip(grants, results[-1], strict=True):
                        self.assertEqual(phase.session.scoped_permissions.get_current_with_event_revision(
                            **asdict(grant)), expected)
                report = meter.report()
                self.assertTrue(report["valid"])
                self.assertEqual(report["windows"][label]["product"]["execute"], 1)
                self.assertEqual(report["windows"].get("individual", {}).get("product", {}).get("execute", 0), 0)
                self.assertEqual(results[-1][-1], (None, None))
                payloads = {"authority_grant_0_grant", "authority_grant_1_grant"}
                self.assertEqual(set(acquired) & payloads, payloads if label == "cold" else set())
        self.assertEqual(results[0], results[1])
        with self.provider.phase_session(expected_history=self.run_storage.history) as owner, owner.admitted_read() as (
            session, _history
        ):
            cursor = session.transactions._storage_phase.observation.cursor
        with (self.provider.phase_session(expected_history=self.run_storage.history) as owner,
              owner.admitted_read(runtime_hint=cursor) as (session, _history)):
            heads = session.transactions._storage_phase.observation.grant_heads
            self.assertEqual({grant for grant, _ in heads}, set(grants[:2]))
            meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
            with meter.enabled(), meter.measure("selected_heads"):
                self.assertEqual(session.scoped_permissions.get_current_set_with_event_revisions(
                    grants=tuple(grants[:2])), results[0][:2])
            self.assertFalse(any(row["method"] == "execute" and not row["driver_internal"]
                                 for row in meter.calls))
        with self.provider.session() as writer, writer.transaction():
            writer._connection.execute(
                "UPDATE scoped_permission_grants SET authority_scope_json=" + self.parameter,
                ('{"provider_id":"fixture.changed"}',),
            )
        with (self.provider.phase_session(expected_history=self.run_storage.history) as owner,
              owner.admitted_read(runtime_hint=cursor) as (session, _history),
              self.assertRaises(ScopedPermissionGrantReadError)):
            session.scoped_permissions.get_current_set_with_event_revisions(grants=tuple(grants[:2]))
        with (self.assertRaises(ScopedPermissionGrantReadError),
              self.run_storage.read("fixture_changed_grants") as phase):
            phase.session.scoped_permissions.get_current_set_with_event_revisions(grants=tuple(grants))

    def reserved_record(self):
        self.arrange()
        self.reserve()
        return self.records()[0]

    def test_journal_readback_is_one_query_and_retains_canonical_validation(self):
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        expected = self.reserved_record()
        identity = expected.reservation.payload["invocation_id"]
        with self.run_storage.write("fixture_joined_read") as phase:
            meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
            with meter.enabled(), meter.measure("journal_readback"):
                observed = phase.session.tool_invocations.get(identity)
            self.assertEqual(observed, expected)
            self.assertIsNot(observed, expected)
            report = meter.report()
            self.assertTrue(report["valid"])
            self.assertEqual(report["windows"]["journal_readback"]["product"]["execute"], 1)
            self.assertIsNone(phase.session.tool_invocations.get(str(uuid4())))

    def test_receipt_locators_cannot_replace_the_canonical_move_or_approval(self):
        expected = self.reserved_record()
        identity = expected.reservation.payload["invocation_id"]
        # Both targets exist, so foreign-key validity cannot hide a selector defect.
        self.next_proposal()
        wrong_move = self.prepared.payload["source_model_move_id"]
        wrong_approval = self.create().payload["approval_id"]
        for role, target in (("tool_move", wrong_move), ("operation_approval", wrong_approval)):
            with (self.subTest(role=role), self.provider.session() as session,
                  self.assertRaises(_RollbackFixture), session.transaction()):
                session._connection.execute(
                    "UPDATE relation_participants SET target_id=" + self.parameter
                    + " WHERE relation_id=" + self.parameter + " AND role=" + self.parameter,
                    (target, identity, role),
                )
                with self.assertRaises(ToolInvocationPersistenceError):
                    session.tool_invocations.get(identity)
                raise _RollbackFixture
        self.assertEqual(self.records()[0], expected)

    def test_missing_or_extra_participants_never_produce_a_partial_receipt(self):
        expected = self.reserved_record()
        identity = expected.reservation.payload["invocation_id"]
        for role in ("operation_approval", "tool_move", "source_model_move"):
            with (self.subTest(role=role), self.provider.session() as session,
                  self.assertRaises(_RollbackFixture), session.transaction()):
                session._connection.execute(
                    "DELETE FROM relation_participants WHERE relation_id=" + self.parameter
                    + " AND role=" + self.parameter, (identity, role),
                )
                with self.assertRaises(ToolInvocationPersistenceError):
                    session.tool_invocations.get(identity)
                raise _RollbackFixture
        self.next_proposal()
        with (self.provider.session() as session, self.assertRaises(_RollbackFixture),
              session.transaction()):
            session._connection.execute(
                "INSERT INTO relation_participants (relation_id,position,role,target_type,target_id) "
                "VALUES (" + ",".join([self.parameter] * 5) + ")",
                (identity, 7, "unexpected", "move", self.prepared.payload["source_model_move_id"]),
            )
            with self.assertRaises(ToolInvocationPersistenceError):
                session.tool_invocations.get(identity)
            raise _RollbackFixture

    def test_projection_drift_after_previous_read_is_not_reused(self):
        expected = self.reserved_record()
        identity = expected.reservation.payload["invocation_id"]
        with self.provider.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE moves SET state='completed' WHERE id=" + self.parameter, (expected.move.id,),
            )
        with (self.run_storage.read("fixture_corrupt_move") as phase,
              self.assertRaises(ToolInvocationPersistenceError)):
            phase.session.tool_invocations.get(identity)

    def test_substituted_approval_reader_keeps_its_original_dispatch(self):
        expected = self.reserved_record()
        with self.run_storage.write("fixture_custom_approval") as phase:
            store = phase.session.tool_invocations
            with patch.object(store._approvals, "get_by_id", wraps=store._approvals.get_by_id) as custom:
                self.assertEqual(store.get(expected.reservation.payload["invocation_id"]), expected)
            custom.assert_called_once_with(expected.reservation.approval.payload["approval_id"])


class SQLiteInvocationReadbackTests(InvocationReadbackContract, unittest.TestCase):
    setUp = journal_fixture.SQLiteJournalTests.setUp
    reopen = journal_fixture.SQLiteJournalTests.reopen
    parameter = "?"

    def test_combined_receipt_uses_both_canonical_identity_indexes(self):
        from branespace.data_layer.agent_custody.tool_invocations import readback
        from branespace.data_layer.transactions.query_parts import statement

        expected = self.reserved_record()
        with self.run_storage.write("fixture_receipt_plan") as phase:
            original = readback._parts
            with patch.object(readback, "_parts", wraps=original) as compiled:
                phase.session.tool_invocations.get(expected.reservation.payload["invocation_id"])
            compiled.assert_called_once()
            sql, parameters = statement(
                original(*compiled.call_args.args, **compiled.call_args.kwargs),
                dialect="sqlite", maximum_rows=readback._MAX_ROWS,
            )
            plan = tuple(row["detail"] for row in phase.session._connection.execute(
                "EXPLAIN QUERY PLAN " + sql, parameters,
            ))
        for index in ("agent_tool_invocation_event_lineage", "agent_tool_approval_event_lineage"):
            self.assertTrue(any("SEARCH events USING INDEX " + index in row for row in plan), plan)


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required")
class PostgreSQLInvocationReadbackTests(InvocationReadbackContract, unittest.TestCase):
    setUp = journal_fixture.PostgreSQLJournalTests.setUp
    reopen = journal_fixture.PostgreSQLJournalTests.reopen
    parameter = "%s"

    def arrange_retained_runtime(self):
        PostgreSQLBindingObservationTests.setUp(self)
        PostgreSQLBindingObservationTests.selected_arrange(self)


class BindingObservationTests(journal_fixture.SelectedJournalFixture, unittest.TestCase):
    setUp = journal_fixture.SQLiteJournalTests.setUp
    reopen = journal_fixture.SQLiteJournalTests.reopen

    def test_source_inputs_are_lent_only_by_the_live_original_fence(self):
        from branespace.app.services.agents.tools.authority.binding_observation import (
            borrowed_source_inputs,
        )

        self.arrange_runtime()
        with self.run_storage.write("fixture_source_inputs") as phase:
            transfer = self.make_transfer(phase)
            tool = transfer.tools[0]
            catalog, generation = tool._catalog, tool._route._runtime_snapshot
            inputs = (object(),)
            transfer.source_inputs[(id(catalog._mounted), id(generation))] = inputs
            retained = transfer.acquired
            try:
                self.assertIs(borrowed_source_inputs(retained, catalog), inputs)
                self.assertIsNone(borrowed_source_inputs({}, catalog))
                with self.assertRaises(TransactionScopeError):
                    borrowed_source_inputs(retained, object())
            finally:
                transfer.close()
            with self.assertRaises(TransactionScopeError):
                borrowed_source_inputs(retained, catalog)

    def make_transfer(self, phase):
        binding = object()
        profile = SimpleNamespace(_require_configuration_identity=lambda: None)
        live = SimpleNamespace(
            _storage=self.run_storage, _binding=binding, _profile=profile, _check=lambda: None
        )
        owner = SimpleNamespace(
            _storage=self.run_storage,
            _history=self.history,
            _binding=binding,
            _closed=False,
            _checking=True,
            _owner_thread=get_ident(),
        )
        runtime = SimpleNamespace(_publication_metadata=object())
        catalog = SimpleNamespace(
            _closed=Event(),
            _authority=SimpleNamespace(
                _closed=False, _home=self.home, _roots=(), _options=object()
            ),
            _provider=self.provider,
            _mounted=SimpleNamespace(loading_result_for_host=lambda **_: runtime),
        )
        tool = SimpleNamespace(
            binding=object(),
            _catalog=catalog,
            _route=SimpleNamespace(_runtime_snapshot=runtime),
            _readiness_revision=1,
            _require_route_current=lambda: None,
        )
        return _BindingObservationTransfer(
            owner, live, profile, (tool,), phase, phase.scope, ("tool",)
        )

    def test_private_binding_getters_keep_the_enclosing_native_exit(self):
        from branespace.app.services.agents.tools.authority.binding_observation import (
            borrowed_prompt_observations,
            borrowed_source_inputs,
        )

        self.arrange_runtime()
        with self.assertRaises(TransactionScopeError), self.run_storage.write("fixture_getters") as phase:
            transfer = self.make_transfer(phase)
            self.addCleanup(transfer.close)
            transfer.owner._prompt_observations = object()
            with patch.object(transfer, "require_native", side_effect=AssertionError("lookup probed")):
                self.assertIs(borrowed_prompt_observations(transfer.acquired), transfer.owner._prompt_observations)
                self.assertIsNone(borrowed_source_inputs(transfer.acquired, transfer.tools[0]._catalog))
            phase.session.events.append(event_type="fixture.lookup_mutation",
                                        source="fixture", actor_id=None, payload={})
            transfer.require_native()

    def test_equal_proof_reuses_raw_facts_and_expires(self):
        self.arrange_runtime()
        for boundary in (
            self.run_storage.write,
            lambda _: self.run_storage._tool_revalidation_readback(),
        ):
            with boundary("fixture.transfer") as phase:
                transfer = self.make_transfer(phase)
                value = object()
                transfer.acquired["exact-mode-and-selector"] = value
                self.assertIs(transfer.for_leaf()["exact-mode-and-selector"], value)
                transfer.close()
                with self.assertRaises(TransactionScopeError):
                    transfer.for_leaf()
            self.assertEqual(self.provider.connection_owner.state().active, 0)

    def test_unchanged_writer_binding_proof_reads_one_clock_per_owned_phase(self):
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        self.arrange_runtime()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        proofs = []
        with meter.enabled():
            for ordinal in range(2):
                with self.run_storage.write("fixture_binding_proof_counts") as phase:
                    with meter.measure(f"acquire-{ordinal}"):
                        transfer = self.make_transfer(phase)
                    proofs.append(transfer.before)
                    with meter.measure(f"reuse-{ordinal}"):
                        for _ in range(12):
                            self.assertIs(transfer.for_leaf(), transfer.acquired)
                    transfer.close()
        report = meter.report()
        self.assertTrue(report["valid"])
        for ordinal in range(2):
            self.assertEqual(report["windows"][f"acquire-{ordinal}"]["product"]["execute"], 1)
            self.assertEqual(report["windows"].get(f"reuse-{ordinal}", {}).get("product", {}).get("execute", 0), 0)
        self.assertNotEqual(proofs[0], proofs[1])

    def test_valid_changed_clock_retires_only_transfer_not_fresh_check(self):
        self.arrange_runtime()
        with self.run_storage.write("fixture.transfer") as phase:
            transfer = self.make_transfer(phase)
            transfer.acquired["original"] = object()
            changed = replace(transfer.before, committed_facts_digest="0" * 64)
            self.assertNotEqual(changed, transfer.before)
            with patch.object(
                phase.session, "observe_core_writer_reads", return_value=changed
            ) as observe:
                fresh = transfer.for_leaf()
                self.assertIs(fresh, transfer.fresh)
                self.assertEqual(fresh, {})
                self.assertTrue(transfer.retired)
                self.assertEqual(transfer.acquired, {})
                fresh["fresh-original-query"] = object()
                self.assertIs(transfer.for_leaf(), fresh)
                self.assertEqual(observe.call_count, 1)
            transfer.close()

    def test_missing_and_contradictory_proof_deny(self):
        self.arrange_runtime()
        with self.run_storage.write("fixture.transfer") as phase:
            transfer = self.make_transfer(phase)
            with (
                patch.object(phase.session, "observe_core_writer_reads", return_value=object()),
                self.assertRaises(TransactionScopeError),
            ):
                transfer.for_leaf()
            self.assertFalse(transfer.retired)
            transfer.close()

    def test_local_mutation_and_savepoint_rollback_never_select_fallback(self):
        self.arrange_runtime()

        class Abort(Exception):
            pass

        for mode in ("direct", "savepoint"):
            with self.subTest(mode=mode):
                before = self.event_rows()
                with self.assertRaises(Abort), self.run_storage.write("fixture.transfer") as phase:
                    transfer = self.make_transfer(phase)
                    if mode == "savepoint":
                        phase.session._connection.execute("SAVEPOINT test_transfer")
                    phase.session.events.append(
                        event_type="fixture.mcp.transfer",
                        actor_id=None,
                        source="fixture",
                        payload={},
                    )
                    if mode == "savepoint":
                        phase.session._connection.execute("ROLLBACK TO test_transfer")
                        phase.session._connection.execute("RELEASE test_transfer")
                    with self.assertRaises(TransactionScopeError):
                        transfer.for_leaf()
                    self.assertFalse(transfer.retired)
                    transfer.close()
                    raise Abort
                self.assertEqual(self.event_rows(), before)

    def test_changed_local_generation_owner_and_readiness_deny(self):
        self.arrange_runtime()
        with self.run_storage.write("fixture.transfer") as phase:
            for name in (
                "generation",
                "publication",
                "readiness",
                "authority",
                "options",
                "catalog_provider",
                "closed",
                "thread",
                "owner",
            ):
                transfer = self.make_transfer(phase)
                tool = transfer.tools[0]
                if name == "generation":
                    tool._route._runtime_snapshot = object()
                elif name == "publication":
                    tool._route._runtime_snapshot._publication_metadata = object()
                elif name == "readiness":
                    tool._readiness_revision += 1
                elif name == "authority":
                    tool._catalog._authority = object()
                elif name == "options":
                    tool._catalog._authority._options = object()
                elif name == "catalog_provider":
                    tool._catalog._provider = object()
                elif name == "closed":
                    transfer.owner._closed = True
                elif name == "thread":
                    transfer.owner._owner_thread = -1
                else:
                    transfer.owner._storage = object()
                with self.subTest(name=name), self.assertRaises(TransactionScopeError):
                    transfer.for_leaf()
                self.assertFalse(transfer.retired)
                transfer.close()

    def test_publication_fence_uses_the_admitted_owner_and_keeps_its_lifetime(self):
        self.arrange_runtime()
        calls = []
        with self.run_storage.write("fixture.transfer") as phase:
            sample = self.make_transfer(phase)
            sample.close()

            @contextmanager
            def publication(**options):
                self.assertIs(options.get("storage_session"), phase.session)
                self.assertIs(options.get("transaction_scope"), phase.scope)
                calls.append("fresh-before")
                yield object()
                calls.append("fresh-after")

            with (
                patch(
                    "branespace.app.services.agents.tools.authority.binding_observation._eligible",
                    return_value=(sample.live, sample.profile, sample.tools),
                ),
                patch(
                    "branespace.app.services.agents.tools.authority.binding_observation._borrow_published_runtime_sources",
                    publication,
                ),
                binding_observation_transfer(
                    sample.owner, object(), phase, phase.scope, ("tool",), result_release=False
                ) as transfer,
            ):
                calls.append("original-callback")
                transfer.acquired["original"] = object()
                self.assertIn("original", transfer.for_leaf())
                calls.append("pure-admission")
            self.assertEqual(
                calls, ["fresh-before", "original-callback", "pure-admission", "fresh-after"]
            )

    def test_incomplete_borrow_preserves_original_preparation_without_observation(self):
        self.arrange_runtime()
        calls = []
        with self.run_storage.write("fixture.transfer") as phase:
            sample = self.make_transfer(phase)
            sample.close()

            @contextmanager
            def incomplete(**_):
                calls.append("fence-enter")
                yield None
                calls.append("fence-exit")

            with (
                patch(
                    "branespace.app.services.agents.tools.authority.binding_observation._eligible",
                    return_value=(sample.live, sample.profile, sample.tools),
                ),
                patch(
                    "branespace.app.services.agents.tools.authority.binding_observation._borrow_published_runtime_sources",
                    incomplete,
                ),
                patch.object(
                    phase.session,
                    "observe_core_writer_reads",
                    side_effect=AssertionError("Ineligible observed"),
                ),
                binding_observation_transfer(
                    sample.owner, object(), phase, phase.scope, ("tool",), result_release=False
                ) as transfer,
            ):
                self.assertIsNone(transfer)
                calls.extend(("original-first-preparation", "original-second-preparation"))
            self.assertEqual(
                calls,
                [
                    "fence-enter",
                    "fence-exit",
                    "original-first-preparation",
                    "original-second-preparation",
                ],
            )

    def test_mutation_after_final_leaf_still_fails_original_witness(self):
        self.arrange_runtime()
        before = self.event_rows()
        with (
            self.assertRaises(TransactionScopeError),
            self.run_storage.write("fixture.transfer") as phase,
        ):
            sample = self.make_transfer(phase)
            sample.close()

            @contextmanager
            def complete(**_):
                yield object()

            with (
                patch(
                    "branespace.app.services.agents.tools.authority.binding_observation._eligible",
                    return_value=(sample.live, sample.profile, sample.tools),
                ),
                patch(
                    "branespace.app.services.agents.tools.authority.binding_observation._borrow_published_runtime_sources",
                    complete,
                ),
                binding_observation_transfer(
                    sample.owner, object(), phase, phase.scope, ("tool",), result_release=False
                ) as transfer,
            ):
                transfer.for_leaf()
                phase.session.events.append(
                    event_type="fixture.mcp.exit", actor_id=None, source="fixture", payload={}
                )
        self.assertEqual(self.event_rows(), before)

    def test_original_dispatch_rejects_foreign_receivers_and_replacement(self):
        from types import FunctionType

        from branespace.app.services.agents.tools.authority.binding_observation import (
            _original_dispatch,
        )

        class Owner:
            def inspect(self):
                return None

            @staticmethod
            def scalar():
                return None

            @property
            def identity(self):
                return 1

        dispatch = tuple(
            (
                (name, value)
                for name, value in Owner.__dict__.items()
                if isinstance(value, (FunctionType, staticmethod, classmethod, property))
            )
        )
        first, second = (Owner(), Owner())
        self.assertTrue(_original_dispatch(first, Owner, dispatch))
        first.inspect = second.inspect
        self.assertFalse(_original_dispatch(first, Owner, dispatch))
        del first.inspect
        with patch.object(Owner, "scalar", staticmethod(lambda: None)):
            self.assertFalse(_original_dispatch(first, Owner, dispatch))
        with patch.object(Owner, "identity", property(lambda _: 1)):
            self.assertFalse(_original_dispatch(first, Owner, dispatch))


class InvocationParentObservationTests(
    currentness_fixture.SelectedWorkerFixture, unittest.TestCase
):
    setUp = currentness_fixture.SQLiteWorkerCurrentnessTests.setUp
    reopen = currentness_fixture.SQLiteWorkerCurrentnessTests.reopen

    def test_writer_composition_owns_one_configuration_observation(self):
        from contextlib import nullcontext

        self.arrange()
        selected = self.outer._selected
        for custom in (False, True):
            with self.subTest(custom=custom), self.storage.write("fixture_configuration") as phase:
                reader = phase.session.preparation_changes
                with (
                    patch.object(type(selected), "composition", wraps=selected.composition)
                    if custom else nullcontext(),
                    patch.object(reader, "read", wraps=reader.read) as reads,
                ):
                    self.outer._read_composition(self.claim.delegation, (), phase=phase)
                profile_reads = [call for call in reads.call_args_list
                                 if not call.kwargs.get("runtime_only", False)]
                self.assertEqual(len(profile_reads), 2 if custom else 1)

    def test_owned_configuration_rejects_callback_writes_even_after_savepoint_rollback(self):
        from branespace.app.services.agents.runs.function_tools.execution import (
            selected_currentness,
        )

        self.arrange()
        original = selected_currentness._require_typed_authorizations
        for rollback in (False, True):
            with (
                self.subTest(rollback=rollback), self.assertRaises(TransactionScopeError),
                self.storage.write("fixture_configuration_mutation") as phase,
            ):
                def mutate(*args, rollback=rollback, **kwargs):
                    original(*args, **kwargs)
                    connection = phase.session._connection
                    if rollback:
                        connection.execute("SAVEPOINT configuration_callback")
                    phase.session.events.append(
                        event_type="fixture.configuration_callback", source="fixture",
                        actor_id=None, payload={},
                    )
                    if rollback:
                        connection.execute("ROLLBACK TO configuration_callback")
                        connection.execute("RELEASE configuration_callback")

                with (patch.object(selected_currentness, "_require_typed_authorizations", mutate),
                      invocation_parent_rows(self.outer, phase) as rows):
                    self.outer._rows(phase=phase, row_read=rows)
                    self.outer._read_composition(self.claim.delegation, (), phase=phase, _parent_rows=rows)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.list_events_by_type(
                event_types=("fixture.configuration_callback",),
            ), ())

    def test_composition_borrows_only_its_exact_parent_entry(self):
        import sys

        from branespace.app.services.agents.tools.execution import model_claim_inputs

        self.arrange()
        with self.storage.write("fixture_parent_entry") as phase, invocation_parent_rows(self.outer, phase) as rows:
            self.outer._rows(phase=phase, row_read=rows)
            transactions = phase.session.transactions
            original, callers = transactions.phase_checkpoint, []
            def checkpoint(scope):
                callers.append(sys._getframe(1).f_code)
                return original(scope)
            code = self.outer._read_composition.__func__.__code__
            with patch.object(transactions, "phase_checkpoint", checkpoint):
                self.outer._read_composition(self.claim.delegation, (), phase=phase, _parent_rows=rows)
                self.assertNotIn(code, callers)
                self.outer._read_composition(self.claim.delegation, (), phase=phase, _parent_rows=object())
                self.assertEqual(callers.count(code), 1)
            native, exits = transactions.require_phase_unchanged, []
            def unchanged(*args):
                exits.append(sys._getframe(1).f_code)
                return native(*args)
            with (patch.object(model_claim_inputs, "current_claim_inputs", return_value=SimpleNamespace(rows=rows)),
                  patch.object(transactions, "require_phase_unchanged", unchanged)):
                rows.require_native()  # The existing claim path deliberately omits its own probe.
                self.assertEqual(exits, [])
                self.outer._read_composition(self.claim.delegation, (), phase=phase, _parent_rows=rows)
                self.assertIn(code, exits)  # Composition must still close its native callback boundary.

    def request(self):
        turn = self.outer._turn
        return FunctionToolInvocationCurrentnessRequest(
            self.history,
            self.claim.job.id,
            self.claim.run.id,
            self.claim.delegation.delegation_id,
            turn.turn_id,
            turn.conversation_id,
            turn.accepted_event_sequence,
            turn.execution_profile,
        )

    def test_same_phase_foreign_scope_thread_reentry_and_malformed_facts_deny(self):
        self.arrange()
        request = self.request()
        with self.storage.write("fixture_guard") as phase:
            session = phase.session
            read = session.read_function_tool_invocation_currentness
            with self.assertRaises(TransactionScopeError):
                read(request, scope=object())
            with invocation_parent_rows(self.outer, phase) as rows:
                with (
                    ThreadPoolExecutor(max_workers=1) as executor,
                    self.assertRaises(TransactionScopeError),
                ):
                    executor.submit(rows.read).result(2)
                with (
                    patch.object(
                        type(session),
                        "read_function_tool_invocation_currentness",
                        side_effect=lambda *a, **kw: rows.read(),
                    ),
                    self.assertRaises(TransactionScopeError),
                ):
                    rows.read()
                facts = read(request, scope=phase.scope)
                for bad in (
                    replace(facts, private_turn=None),
                    replace(facts, conversation_ownership=None),
                    replace(facts, request=replace(request, execution_profile="different")),
                ):
                    with self.assertRaises(ValueError):
                        rows.require_facts(bad)

    def test_parent_rows_share_the_owner_cut_without_an_independent_clock_read(self):
        self.arrange()
        with self.storage.write("fixture_change") as phase:
            session = phase.session
            with invocation_parent_rows(self.outer, phase) as rows:
                original = self.outer._rows(phase=phase, row_read=rows)
                with (
                    patch.object(
                        type(session), "observe_core_writer_reads",
                        side_effect=AssertionError("Parent facts opened a second observation"),
                    ),
                    patch.object(
                        type(session), "read_function_tool_invocation_currentness",
                        wraps=session.read_function_tool_invocation_currentness,
                    ) as read,
                ):
                    # Substituting the acquired reader must still fail closed.
                    with self.assertRaises(TransactionScopeError):
                        rows.read()
                    read.assert_not_called()
                with patch.object(
                    type(session), "observe_core_writer_reads",
                    side_effect=AssertionError("Parent facts opened a second observation"),
                ):
                    self.assertEqual(self.outer._rows(phase=phase, row_read=rows), original)

    def test_mutation_and_rolled_back_savepoint_in_callback_interval_deny(self):
        self.arrange()
        for mode in ("raw", "owned", "savepoint"):
            with (
                self.subTest(mode=mode),
                self.assertRaises(TransactionScopeError),
                self.storage._tool_revalidation_readback() as phase,
                invocation_parent_rows(self.outer, phase) as rows,
            ):
                self.outer._rows(phase=phase, row_read=rows)
                connection = phase.session._connection
                if mode == "savepoint":
                    connection.execute("SAVEPOINT parent_facts")
                values = dict(
                    event_type="fixture.parent_mutation",
                    actor_id=None,
                    source="fixture",
                    payload={},
                )
                if mode == "owned":
                    phase.session.events.append_in_current_transaction(scope=phase.scope, **values)
                else:
                    phase.session.events.append(**values)
                if mode == "savepoint":
                    connection.execute("ROLLBACK TO SAVEPOINT parent_facts")
                    connection.execute("RELEASE SAVEPOINT parent_facts")
                self.outer._rows(phase=phase, row_read=rows)

    def test_custom_composition_does_not_reuse_parent_rows(self):
        self.arrange()
        with self.storage.write("fixture_composition") as phase:
            for owner, names in (
                (self.outer, ("read_initial_boundary", "_require_composition_binding")),
                (self.outer._selected, ("initial_composition", "composition")),
            ):
                for name in names:
                    with (
                        self.subTest(method=name),
                        patch.object(type(owner), name, lambda *a, **kw: None),
                        invocation_parent_rows(self.outer, phase) as rows,
                    ):
                        self.assertIsNone(rows)

    def test_class_custom_and_attachment_cases_choose_original_before_read(self):
        self.arrange()
        with (
            self.storage.write("fixture_generic") as phase,
            patch.object(
                type(phase.session),
                "read_function_tool_invocation_currentness",
                side_effect=AssertionError("Ineligible acquired facts"),
            ),
        ):
            for name in (
                "_rows",
                "_require_parent_facts",
                "_require_turn_current",
                "_read_turn_claim",
                "_require_turn_claim_rows",
            ):
                with (
                    self.subTest(method=name),
                    patch.object(FunctionToolRunCurrentness, name, lambda *a, **kw: None),
                    invocation_parent_rows(self.outer, phase) as rows,
                ):
                    self.assertIsNone(rows)
            with (
                patch.object(self.outer, "_memory", object()),
                invocation_parent_rows(self.outer, phase) as rows,
            ):
                # Parent rows carry no Memory authority. Its separate composition
                # validator still owns pair/grant checks in this same phase.
                self.assertIsNotNone(rows)
            for name in (
                "inspect_fixture_computer_currentness",
                "_inspect_mounted_resource",
                "_prepare_mounted_resource",
            ):
                with (
                    self.subTest(computer=name),
                    patch.object(type(self.outer._computer), name, lambda *a, **kw: None),
                    invocation_parent_rows(self.outer, phase) as rows,
                ):
                    self.assertIsNone(rows)
            turn = self.outer._turn
            with (
                patch.object(self.outer, "_turn", None),
                invocation_parent_rows(self.outer, phase) as rows,
            ):
                self.assertIsNone(rows)
            with (
                patch.object(
                    self.outer,
                    "_turn",
                    replace(
                        turn,
                        attachments=(
                            AgentSessionTurnAttachment(
                                1, str(uuid4()), str(uuid4()), "1" * 64, "fixture", "text/plain", 0
                            ),
                        ),
                        attachment_egress_confirmed=True,
                    ),
                ),
                invocation_parent_rows(self.outer, phase) as rows,
            ):
                self.assertIsNone(rows)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLBindingObservationTests(journal_fixture.SelectedJournalFixture, unittest.TestCase):
    def setUp(self):
        import tempfile

        from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture

        if getattr(PostgreSQLRestoreFixture, "__unittest_skip__", False):
            self.skipTest(PostgreSQLRestoreFixture.__unittest_skip_why__)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.binding_native = PostgreSQLRestoreFixture()
        self.addCleanup(self.binding_native.doCleanups)
        self.binding_native.setUp()
        self.destination = self.binding_native.runtime
        self.store_id = self.binding_native.identity.store_id
        self.provider = self.reopen()

    reopen = journal_fixture.PostgreSQLJournalTests.reopen

    make_transfer = BindingObservationTests.make_transfer

    def selected_arrange(self):
        from dataclasses import replace

        from branespace.data_layer.postgresql.database.connection import PostgreSQLConnectionOwner
        from branespace.data_layer.postgresql.runtime.provider_selection import (
            require_selected_revision,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageRevision

        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
            revision = CoreStorageRevision(
                history.identity, 1, "a" * 64, history.identity.bootstrap_digest
            )
            require_selected_revision(session._connection, revision)
        owner = PostgreSQLConnectionOwner(
            self.destination, expected_revision=revision, expected_history=history
        )
        self.addCleanup(owner.close)
        self.provider = replace(
            self.provider,
            expected_revision=revision,
            expected_history=history,
            connection_owner=owner,
        )
        self.arrange_runtime()

    def test_committed_projection_change_retires_transfer_and_fresh_check_succeeds(self):
        from branespace.data_layer.postgresql.database.connection import open_connection

        self.selected_arrange()
        with self.run_storage.write("fixture.transfer") as phase:
            transfer = self.make_transfer(phase)
            original = phase.session.runtime.get_job(self.parents["job_id"])
            transfer.acquired["original"] = original
            before_head = phase.session.events.head_sequence()
            with open_connection(self.destination) as independent:
                cursor = independent.execute(
                    "UPDATE jobs SET updated_at=%s WHERE id=%s",
                    ("2026-10-31T09:01:02.000Z", self.parents["job_id"]),
                )
                self.assertEqual(cursor.rowcount, 1)
            self.assertEqual(phase.session.events.head_sequence(), before_head)
            fresh = transfer.for_leaf()
            self.assertTrue(transfer.retired)
            self.assertIs(fresh, transfer.fresh)
            self.assertEqual(fresh, {})
            current = phase.session.runtime.get_job(self.parents["job_id"])
            self.assertEqual(current.state, original.state)
            self.assertNotEqual(current.updated_at, original.updated_at)
            fresh["original-second-query"] = current
            self.assertIs(transfer.for_leaf(), fresh)
            transfer.close()
