"""Real OAuth tool dispatch retains one selected canonical Core history."""

import os
import sys
import time
import unittest
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStoragePhase
from branespace.app.services.agents.tools.execution.custody import ToolCustodyError
from branespace.app.services.agents.tools.execution.local import ToolInvocationOutcomeUnknown
from branespace.app.services.agents.tools.execution.operations import FunctionToolInvocationJournal
from branespace.app.services.agents.tools.preparation.observations import PreparationObservations
from branespace.app.services.governance.connections.execution.tools import (
    RemoteToolExecutionUnavailable,
    RemoteToolSettlementUnavailable,
)
from branespace.app.services.governance.connections.lifecycle import storage as provider_selection
from branespace.data_layer.authorization_journal.resource.resource_custody import (
    TOOL_CUSTODY_CLOSED_EVENT,
    OAuthResourceUseUnavailable,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.ports.external_authorizations.ceremonies import AuthorizationCeremonyConflict
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from tests.integration.agents.function_tools.remote_storage import fixture as execution
from tests.integration.agents.function_tools.remote_storage.oauth_fixture import (
    TOKEN,
    OAuthToolFixture,
)
from tests.integration.agents.function_tools.remote_storage.test_execution import (
    SelectedRemoteContract,
)
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.extensions.mcp_gateway import fault_server, reply


class OAuthToolContract(OAuthToolFixture):
    assert_unknown = SelectedRemoteContract.assert_unknown
    revoke_leaf = SelectedRemoteContract.revoke_leaf

    def closure(self, record):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.tool_invocations.inspect_credential_custody_closure(
                record.reservation.payload["invocation_id"], required=False
            )

    def unknown_response(self, *, text=None):
        response = {"content": [{"type": "text", "text": text or "synthetic remote error"}]}
        if text is None:
            response["isError"] = True
        with (
            fault_server(self.http, lambda body, _: reply(body, response)) as seen,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(len(seen), 1)
        return self.assert_unknown()

    def test_committed_dispatch_precedes_credential_release_and_result_settles(self):
        with self.ready_tool():
            read, released = self.vault.read_secret, []

            def checked_read(reference):
                (current,) = self.records()
                self.assertIsNotNone(current.dispatch)
                self.assertIsNone(current.settlement)
                with self.assertRaises(AuthorizationCeremonyConflict):
                    self.check_use()
                released.append(reference)
                return read(reference)

            def behavior(body, headers):
                self.assertEqual(headers["Authorization"], "Bearer " + TOKEN)
                self.assertEqual(body["method"], "tools/call")
                return reply(
                    body, {"content": [{"type": "text", "text": "private-selected-result"}]}
                )

            with (
                patch.object(self.vault, "read_secret", side_effect=checked_read),
                fault_server(self.http, behavior) as seen,
            ):
                result = self.invoke()
            self.assertEqual(len(seen), 1)
            self.assertTrue(released)
            self.assertEqual(result.observation.payload["settlement"], "succeeded")
            (record,) = self.records()
            self.assertEqual(record.move.state, MoveState.COMPLETED)
            self.check_use()
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(
                    session.tool_invocations.get(record.reservation.payload["invocation_id"]),
                    record,
                )
                durable = repr(session.events.list_events())
                for private in (TOKEN, "private-selected-result", "private-request-marker"):
                    self.assertNotIn(private, durable)

    def test_unknown_remote_result_closes_only_proved_host_custody(self):
        with self.ready_tool():

            def behavior(body, _):
                (current,) = self.records()
                self.assertIsNone(self.closure(current))
                self.assertFalse(self.executor._live._provider_finished)
                with self.assertRaises(AuthorizationCeremonyConflict):
                    self.check_use()
                return reply(
                    body,
                    {"isError": True, "content": [{"type": "text", "text": "synthetic unknown"}]},
                )

            with (
                fault_server(self.http, behavior) as seen,
                self.assertRaises(ToolInvocationOutcomeUnknown),
            ):
                self.invoke()
            self.assertEqual(len(seen), 1)
            current = self.assert_unknown()
            closed = self.closure(current)
            self.assertEqual(closed["receipt_record"]["closure_method"], "provider_call_ended")
            self.check_use()
            self.assertEqual(self.records(), (current,))

    def test_reflection_rejects_recipient_and_retains_unknown_custody(self):
        with self.ready_tool():
            current = self.unknown_response(text=TOKEN)
            self.assertIsNone(self.closure(current))
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                rejected = session.tool_invocations.inspect_oauth_recipient_rejection(
                    current.reservation.payload["invocation_id"]
                )
                self.assertEqual(
                    rejected["invocation_id"], current.reservation.payload["invocation_id"]
                )
                self.assertNotIn(TOKEN, repr(session.events.list_events()))
            with self.assertRaises(AuthorizationCeremonyConflict):
                self.check_use()

    def test_failed_reflection_write_never_exposes_result_or_releases_the_fence(self):
        with self.ready_tool():
            with patch.object(
                self.storage.tool_invocations,
                "invalidate_oauth_recipient",
                side_effect=ValueError("synthetic rejection unavailable"),
            ):
                current = self.unknown_response(text=TOKEN)
            self.assertTrue(self.catalog._closed.is_set())
            self.assertIsNone(self.closure(current))
            with self.assertRaises(AuthorizationCeremonyConflict):
                self.check_use()

    def test_failed_closure_keeps_unknown_and_requires_explicit_proof(self):
        with self.ready_tool():
            store = self.storage.tool_invocations
            with patch.object(
                store,
                "close_credential_custody",
                side_effect=ValueError("synthetic closure unavailable"),
            ):
                current = self.unknown_response()
            self.assertIsNone(self.closure(current))
            with self.assertRaises(AuthorizationCeremonyConflict):
                self.check_use()
            with (
                self.reopen().session() as session,
                session.transaction() as scope,
                self.assertRaises(OAuthResourceUseUnavailable),
            ):
                session.tool_invocations.close_credential_custody(
                    scope=scope,
                    expected=current,
                    closure_method="provider_call_ended",
                    require_evidence=lambda _: True,
                )
            self.assertIsNone(self.closure(current))
            self.assertEqual(self.records(), (current,))

    def test_lost_dispatch_ack_releases_no_token_and_sends_no_request(self):
        with self.ready_tool():
            transaction, lost = self.storage.transaction, []

            @contextmanager
            def uncertain():
                with transaction() as scope:
                    yield scope
                    rows = self.storage.tool_invocations.list_for_run(self.parents["run_id"])
                    dispatched = rows and rows[0].dispatch is not None
                if dispatched and not lost:
                    lost.append(True)
                    raise TransactionCommitOutcomeUnknownError(
                        "synthetic lost dispatch acknowledgement"
                    )

            with (
                patch.object(self.storage, "transaction", uncertain),
                patch.object(self.vault, "read_secret") as secret,
                fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen,
                self.assertRaises(ToolInvocationOutcomeUnknown),
            ):
                self.invoke()
            self.assertEqual(lost, [True])
            self.assertEqual(seen, [])
            secret.assert_not_called()
            self.assert_unknown()

    def test_revocation_after_dispatch_prevents_credential_release(self):
        with self.ready_tool():
            mark = self.executor._mark

            def revoked(context):
                result = mark(context)
                self.revoke_leaf()
                return result

            with (
                patch.object(self.executor, "_mark", revoked),
                patch.object(self.vault, "read_secret") as secret,
                fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen,
                self.assertRaises(ToolInvocationOutcomeUnknown),
            ):
                self.invoke()
            self.assertEqual(seen, [])
            secret.assert_not_called()
            self.assert_unknown()

    def test_revocation_during_vault_read_prevents_authenticated_request(self):
        with self.ready_tool():
            read, released = self.vault.read_secret, []

            def revoked(reference):
                secret = read(reference)
                released.append(reference)
                self.revoke_leaf()
                return secret

            with (
                patch.object(self.vault, "read_secret", side_effect=revoked),
                fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen,
                self.assertRaises(ToolInvocationOutcomeUnknown),
            ):
                self.invoke()
            self.assertEqual(len(released), 1)
            self.assertEqual(seen, [])
            self.assert_unknown()

    def test_lost_settlement_readback_never_releases_or_replays_result(self):
        with self.ready_tool():
            read, lost = self.journal._read_record, []

            def uncertain(identity, **kwargs):
                record = read(identity, **kwargs)
                if (
                    record is not None
                    and record.settlement is not None
                    and kwargs.get("scope") is None
                    and not lost
                ):
                    lost.append(True)
                    raise ValueError("synthetic lost settlement readback")
                return record

            with (
                patch.object(self.journal, "_read_record", uncertain),
                fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen,
                self.assertRaises(RemoteToolSettlementUnavailable),
            ):
                self.invoke()
            self.assertEqual(lost, [True])
            self.assertEqual(len(seen), 1)
            self.assertEqual(self.records()[0].settlement["settlement"], "succeeded")
            with self.assertRaises(ToolCustodyError):
                self.custody.transcript_handle()
            with self.assertRaises(RemoteToolExecutionUnavailable):
                self.invoke()

    def test_closure_requires_exact_scope_record_and_nonconflicting_history(self):
        with self.ready_tool():
            current = self.unknown_response()
            expected = self.closure(current)
            with self.reopen().session() as session, session.transaction() as scope:
                store = session.tool_invocations
                args = dict(
                    scope=scope,
                    expected=current,
                    closure_method="provider_call_ended",
                    require_evidence=lambda value: self.assertEqual(value, current),
                )
                before = session.events.list_events()
                self.assertEqual(store.close_credential_custody(**args), expected)
                self.assertEqual(session.events.list_events(), before)
                with self.assertRaises(OAuthResourceUseUnavailable):
                    store.close_credential_custody(
                        **(args | {"closure_method": "owner_reconciled"})
                    )
                with self.assertRaises(OAuthResourceUseUnavailable):
                    store.close_credential_custody(
                        **(
                            args
                            | {
                                "expected": replace(
                                    current, dispatch_event_id="synthetic-stale-dispatch"
                                )
                            }
                        )
                    )
                with self.reopen().session() as foreign, self.assertRaises(TransactionScopeError):
                    foreign.tool_invocations.close_credential_custody(**args)
            with self.assertRaises(TransactionScopeError):
                self.storage.tool_invocations.close_credential_custody(**args)
            self.assertEqual(self.closure(current), expected)
            self.assertEqual(self.records(), (current,))

    def test_proactive_refresh_precedes_reservation_and_keeps_saved_binding(self):
        with self.ready_tool(expires_in=180, prepare_execution=False):
            previous = self.authorization
            metadata = next(
                value.payload["candidate_metadata"]
                for value in previous.validations
                if value.digest == previous.pointer["validation_fact_digest"]
            )
            actual_ns = time.time_ns
            offset = metadata["expires_at_epoch_ms"] * 1_000_000 - 90_000_000_000 - actual_ns()
            self.assertGreater(offset, 0)

            def now_ns():
                return actual_ns() + offset

            def now_utc(timezone=UTC):
                return datetime.fromtimestamp(now_ns() / 1_000_000_000, timezone)

            journal_type = execution.FunctionToolInvocationJournal

            def journal(**fields):
                return journal_type(
                    **(fields | {"utc_now": lambda: now_utc().replace(microsecond=0)})
                )

            def behavior(body, headers):
                self.assertEqual(headers["Authorization"], "Bearer synthetic-tool-refreshed")
                return reply(
                    body, {"content": [{"type": "text", "text": "selected refreshed result"}]}
                )

            with (
                patch.object(time, "time_ns", side_effect=now_ns),
                patch.object(time, "time", side_effect=lambda: now_ns() / 1_000_000_000),
                patch.object(execution, "datetime", wraps=datetime) as dates,
                patch.object(execution, "FunctionToolInvocationJournal", side_effect=journal),
                self.network(
                    (
                        {
                            "access_token": "synthetic-tool-refreshed",
                            "token_type": "Bearer",
                            "expires_in": 3600,
                        },
                    )
                ),
                fault_server(self.http, behavior) as seen,
            ):
                dates.now.side_effect = now_utc
                self.prepare_execution()
                result = self.invoke()
            self.assertEqual(result.observation.payload["settlement"], "succeeded")
            self.assertEqual(len(seen), 1)
            self.assertEqual(len(self.sockets), 1)
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                current = self.authorization_journal(session).get_authorization(
                    previous.pointer["authorization_id"]
                )
            self.assertEqual(current.binding, previous.binding)
            self.assertEqual(
                current.pointer["bundle_revision"], previous.pointer["bundle_revision"] + 1
            )
            self.assertEqual(
                self.records()[0].reservation.payload["oauth_fences"]["credential_revision"],
                current.pointer["bundle_revision"],
            )

    def test_captured_provider_survives_ambient_selection_change(self):
        with self.ready_tool():
            with (
                patch.object(
                    provider_selection,
                    "select_core_storage",
                    side_effect=ValueError("synthetic ambient change"),
                ) as ambient,
                fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen,
            ):
                result = self.invoke()
            ambient.assert_not_called()
            self.assertEqual(len(seen), 1)
            self.assertEqual(result.observation.payload["settlement"], "succeeded")
            self.assertEqual(self.records()[0].settlement["settlement"], "succeeded")

    def test_custody_receipt_read_owns_one_coherent_snapshot(self):
        with self.ready_tool():
            current = self.unknown_response()
            with self.reopen().session(readonly=True) as session:
                original, observed = type(session.tool_invocations).get, []

                def coherent(store, identity):
                    session.require_coherent_read()
                    observed.append(identity)
                    return original(store, identity)

                with patch.object(type(session.tool_invocations), "get", coherent):
                    receipt = session.tool_invocations.inspect_credential_custody_closure(
                        current.reservation.payload["invocation_id"]
                    )
                self.assertEqual(
                    receipt["invocation_id"], current.reservation.payload["invocation_id"]
                )
                self.assertEqual(observed, [current.reservation.payload["invocation_id"]])
                with self.assertRaises(TransactionScopeError):
                    session.require_coherent_read()

    def test_lost_closure_ack_preserves_canonical_proof_without_replaying_effect(self):
        with self.ready_tool():
            transaction, lost = self.storage.transaction, []

            @contextmanager
            def uncertain():
                with transaction() as scope:
                    yield scope
                    closed = any(
                        event.event_type == TOOL_CUSTODY_CLOSED_EVENT
                        for event in self.storage.events.list_events()
                    )
                if closed and not lost:
                    lost.append(True)
                    raise TransactionCommitOutcomeUnknownError(
                        "synthetic lost closure acknowledgement"
                    )

            with patch.object(self.storage, "transaction", uncertain):
                current = self.unknown_response()
            self.assertEqual(lost, [True])
            self.assertIsNotNone(self.closure(current))
            self.check_use()
            self.assertEqual(self.records(), (current,))

    def test_unknown_invocation_borrows_run_owner_and_discards_before_custody_recovery(self):
        with self.ready_tool():
            observed = self.enterContext(PreparationObservations(provider=self.run_storage.provider,
                history=self.run_storage.history, require_local=self.profile._require_configuration_identity))
            with self.run_storage.observe_prompt(observed):
                self.gate._prompt_observations = observed
                try:
                    current = self.unknown_response()
                    self.assertIsNotNone(self.closure(current))
                    self.assertIs(self.gate._prompt_observations, observed)
                    self.assertIs(self.run_storage._prompt_observations, observed)
                    observed.require_open()
                    self.assertGreater(observed._discard_revision, 0)
                finally:
                    self.gate._prompt_observations = None
            self.assertIsNone(self.run_storage._prompt_observations)
            observed.require_open()

    def test_actual_invocation_lends_one_owner_to_catalog_and_settlement_reads(self):
        from branespace.data_layer.agent_custody.graph_sets.catalog_bindings import (
            _read_binding_rows,
        )
        from branespace.data_layer.authorization_journal.source.current_slot import (
            read_current_slot_pair,
        )
        from branespace.data_layer.authorization_journal.source.remote_current import _read_head
        from branespace.data_layer.transactions.fact_readers import FactComponents
        from branespace.data_layer.transactions.leased_handles import LeaseConnection
        from branespace.data_layer.transactions.observations import read_serialized_clock

        with self.ready_tool():
            visits, owners, operations = [], set(), set()
            phases, joined_fences, clock_cuts = [], [], []
            binding_statements = []
            binding_codes = {_read_binding_rows.__code__, _read_head.__code__, read_current_slot_pair.__code__}
            with self.reopen().session(readonly=True) as session:
                code = type(session.catalog_operations)._require_recipient.__code__
                fence_code = type(session.tool_invocations).require_oauth_fence.__code__
            read_code, clock_code = FactComponents.read.__code__, read_serialized_clock.__code__
            phase_code = RunStoragePhase.__init__.__code__
            revalidation_code = FunctionToolInvocationJournal._revalidate.__code__

            def observe(frame, event, _):
                if event != "call":
                    return
                if (frame.f_code is LeaseConnection._invoke_native.__code__
                        and getattr(frame.f_locals["call"], "__name__", None) == "execute"):
                    caller = frame.f_back
                    while caller is not None:
                        if caller.f_code in binding_codes:
                            binding_statements.append(caller.f_code.co_name)
                            break
                        caller = caller.f_back
                if frame.f_code is read_code and frame.f_back.f_code is clock_code:
                    clock = frame.f_back.f_locals
                    if clock["checkpoint"] is not None:
                        clock_cuts.append(clock["checkpoint"])
                if frame.f_code is phase_code:
                    phases.append(frame.f_locals["operation"])
                if frame.f_code is fence_code and frame.f_back.f_code is revalidation_code:
                    current = self.run_storage._phase
                    joined_fences.append(current.operation == "tool_revalidation"
                        and frame.f_locals["self"] is current.session.tool_invocations)
                if frame.f_code is not code:
                    return
                store = frame.f_locals["self"]
                phase = store._transactions._storage_phase
                owner = None if phase is None else getattr(phase.session, "_prompt_observations", None)
                visits.append(owner is not None and owner is self.gate._prompt_observations)
                if owner is not None:
                    owners.add(owner)
                if self.run_storage._phase is not None:
                    operations.add(self.run_storage._phase.operation)

            self.assertIsNone(sys.getprofile())
            with fault_server(self.http, lambda body, _: reply(body, {
                "content": [{"type": "text", "text": "local fixture result"}],
            })) as seen:
                sys.setprofile(observe)
                try:
                    result = self.invoke()
                finally:
                    sys.setprofile(None)
            self.assertEqual(result.observation.payload["settlement"], "succeeded")
            self.assertEqual(len(seen), 1)
            self.assertGreater(len(visits), 3)
            self.assertGreater(len(joined_fences), 0)
            self.assertTrue(all(joined_fences))
            self.assertNotIn("remote_tool_oauth_fence", phases)
            if isinstance(self, SQLiteOAuthToolTests):
                self.assertEqual(len(joined_fences), 9)
                self.assertEqual(phases.count("tool_revalidation"), 10)
            self.assertTrue(all(visits), visits)
            self.assertEqual(len(owners), 1)
            # Each protected native cut reads its clock once despite all the
            # actual catalog/authorization proof checks. Writer interval entry
            # retains its independent fresh clock acquisition.
            if isinstance(self, SQLiteOAuthToolTests):
                self.assertGreater(len(clock_cuts), 2)
                self.assertEqual(len(clock_cuts), len(set(clock_cuts)))
            self.assertTrue({"tool_preparation", "tool_reservation", "tool_settlement"} <= operations, operations)
            self.assertIsNone(self.gate._prompt_observations)
            self.assertIsNone(self.run_storage._prompt_observations)
            (owner,) = owners
            self.assertTrue(owner._closed)
            self.assertFalse(owner._prompt_answers)
            if isinstance(self, SQLiteOAuthToolTests):
                # Real dispatch includes every fresh approval, credential and
                # settlement boundary. Repeated helpers inside each unchanged
                # phase must not reacquire their direct binding rows.
                self.assertGreater(binding_statements.count("_read_binding_rows"), 0)
                self.assertLessEqual(binding_statements.count("_read_binding_rows"), 17)
                self.assertGreater(binding_statements.count("read_current_slot_pair"), 0)
                self.assertLessEqual(binding_statements.count("read_current_slot_pair"), 18)


class SQLiteOAuthToolTests(OAuthToolContract, unittest.TestCase):
    def _assert_fixed_invocation_proof_acquisition(self, replacement=None):
        from contextlib import nullcontext

        from branespace.data_layer.sqlite.agents.conversation_turns import composition
        from branespace.data_layer.transactions import observations
        from branespace.data_layer.transactions.canonical_commands import FixedPromptObservation

        constructor = FixedPromptObservation.__init__.__code__
        batch = observations._PROMPT_READ_SET_IMPLEMENTATION.__code__
        individual = composition._PROMPT_READ_OBSERVER.__code__
        active, eligible = {}, []

        def observe(frame, event, _):
            if frame.f_code is constructor:
                if event == "call":
                    active[id(frame)] = {"batch": 0, "individual": 0}
                elif event == "return":
                    counts = active.pop(id(frame))
                    if frame.f_locals["self"].proofs:
                        eligible.append(counts)
            elif event == "call" and frame.f_code in (batch, individual):
                parent = frame.f_back
                while parent is not None and parent.f_code is not constructor:
                    parent = parent.f_back
                if parent is not None:
                    active[id(parent)]["batch" if frame.f_code is batch else "individual"] += 1

        target, attribute = ((composition.SQLiteConversationSession, "_observe_prompt_read_set")
                             if replacement == "native" else (observations, "observe_prompt_read_set"))
        substituted = (nullcontext() if replacement is None else
            patch.object(target, attribute, side_effect=AssertionError("Substituted batch must not run.")))
        with self.ready_tool(), substituted as supplied, fault_server(self.http, lambda body, _: reply(body, {
            "content": [{"type": "text", "text": "local fixture result"}],
        })) as seen:
            self.assertIsNone(sys.getprofile())
            sys.setprofile(observe)
            try:
                result = self.invoke()
            finally:
                sys.setprofile(None)
            self.assertEqual(result.observation.payload["settlement"], "succeeded")
            self.assertEqual(len(seen), 1)
            if supplied is not None:
                supplied.assert_not_called()
        self.assertTrue(eligible)
        expected = {"batch": 1, "individual": 0} if replacement is None else {"batch": 0, "individual": 2}
        self.assertTrue(all(counts == expected for counts in eligible), eligible)

    def test_fixed_invocation_acquires_one_proof_set_per_eligible_command(self):
        self._assert_fixed_invocation_proof_acquisition()

    def test_fixed_invocation_uses_individual_proofs_for_replaced_native_batch(self):
        self._assert_fixed_invocation_proof_acquisition("native")

    def test_fixed_invocation_uses_individual_proofs_for_replaced_shared_batch(self):
        self._assert_fixed_invocation_proof_acquisition("shared")

    def test_fixed_invocation_reuses_canonical_oauth_provenance(self):
        from branespace.data_layer.transactions.canonical_commands import FixedPromptObservation
        from branespace.data_layer.transactions.leased_handles import LeaseConnection

        with self.ready_tool():
            hits, graph_sql = [], []
            def observe(frame, event, value):
                if (event == "return" and frame.f_code is FixedPromptObservation.proof.__code__
                        and value is not None):
                    hits.append(frame.f_locals["dependency"])
                if (event != "call" or frame.f_code is not LeaseConnection._invoke_native.__code__
                        or getattr(frame.f_locals["call"], "__name__", None) != "execute"):
                    return
                caller, graph, command = frame.f_back, False, False
                while caller is not None:
                    module = caller.f_globals.get("__name__", "")
                    graph |= module.endswith("ceremony_graph_reads") or (
                        module.endswith("ceremony_graph") and caller.f_code.co_name == "_read_graph_rows")
                    command |= (module.endswith("tool_invocations.commands")
                                and caller.f_code.co_name == "_apply")
                    caller = caller.f_back
                if graph and command:
                    graph_sql.append(True)

            with fault_server(self.http, lambda body, _: reply(body, {
                "content": [{"type": "text", "text": "local fixture result"}],
            })) as seen:
                self.assertIsNone(sys.getprofile())
                sys.setprofile(observe)
                try:
                    result = self.invoke()
                finally:
                    sys.setprofile(None)
            self.assertEqual(result.observation.payload["settlement"], "succeeded")
            self.assertEqual(len(seen), 1)
            self.assertGreater(hits.count("authorization"), 2)
            self.assertEqual(graph_sql, [])

    setUp = SelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


class NativeOAuthToolContract(OAuthToolContract):
    """Correct seams for selected native wrappers; the SQLite baseline stays intact."""

    @contextmanager
    def fail_custody_write(self, *, operation, method):
        transaction, injected = self.journal._transaction, []

        @contextmanager
        def failing_writer(current_operation="tool_invocation"):
            with transaction(current_operation) as phase:
                if current_operation != operation:
                    yield phase
                    return

                def unavailable(**values):
                    # Fault the public repository actually reached by this
                    # admitted writer, after its original host evidence passes.
                    self.assertIs(values["scope"], phase.scope)
                    phase.require(scope=values["scope"])
                    self.assertIsNone(values["require_evidence"](values["expected"]))
                    injected.append(values["expected"].reservation.payload["invocation_id"])
                    raise ValueError("synthetic custody write unavailable")

                with patch.object(phase.session.tool_invocations, method, side_effect=unavailable):
                    yield phase

        with patch.object(self.journal, "_transaction", failing_writer):
            yield injected

    def test_failed_reflection_write_never_exposes_result_or_releases_the_fence(self):
        with self.ready_tool():
            with self.fail_custody_write(
                operation="remote_tool_recipient_rejection", method="invalidate_oauth_recipient",
            ) as injected:
                current = self.unknown_response(text=TOKEN)
            self.assertEqual(injected, [current.reservation.payload["invocation_id"]])
            self.assertTrue(self.catalog._closed.is_set())
            self.assertIsNone(self.closure(current))
            with self.assertRaises(AuthorizationCeremonyConflict):
                self.check_use()

    def test_failed_closure_keeps_unknown_and_requires_explicit_proof(self):
        with self.ready_tool():
            with self.fail_custody_write(
                operation="remote_tool_credential_closure", method="close_credential_custody",
            ) as injected:
                current = self.unknown_response()
            self.assertEqual(injected, [current.reservation.payload["invocation_id"]])
            self.assertIsNone(self.closure(current))
            with self.assertRaises(AuthorizationCeremonyConflict):
                self.check_use()
            with (
                self.reopen().session() as session,
                session.transaction() as scope,
                self.assertRaises(OAuthResourceUseUnavailable),
            ):
                session.tool_invocations.close_credential_custody(
                    scope=scope,
                    expected=current,
                    closure_method="provider_call_ended",
                    require_evidence=lambda _: True,
                )
            self.assertIsNone(self.closure(current))
            self.assertEqual(self.records(), (current,))

    def test_lost_dispatch_ack_releases_no_token_and_sends_no_request(self):
        with self.ready_tool():
            storage_type = type(self.run_storage)
            write, reached, injected = storage_type.write, [], []
            failure = TransactionCommitOutcomeUnknownError(
                "synthetic lost dispatch acknowledgement"
            )

            @contextmanager
            def uncertain(owner, operation):
                with write(owner, operation) as phase:
                    yield phase
                if owner is self.run_storage and operation == "tool_dispatch_marker":
                    # The real writer committed and closed before its caller
                    # loses acknowledgement. Other stages remain unchanged.
                    reached.append(operation)
                    injected.append(failure)
                    raise failure

            with (
                patch.object(storage_type, "write", uncertain),
                patch.object(self.vault, "read_secret") as secret,
                fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen,
            ):
                with self.assertRaises(ToolInvocationOutcomeUnknown):
                    self.invoke()
                self.assert_unknown()
                self.assertEqual(reached, ["tool_dispatch_marker"])
                self.assertEqual(injected, [failure])
                self.assertEqual(seen, [])
                secret.assert_not_called()

    def test_closure_requires_exact_scope_record_and_nonconflicting_history(self):
        with self.ready_tool():
            current = self.unknown_response()
            expected, evidence = self.closure(current), []

            def prove(value):
                self.assertEqual(value, current)
                evidence.append(value)

            with self.reopen().session() as session:
                with session.transaction() as scope:
                    store = session.tool_invocations
                    args = dict(
                        scope=scope,
                        expected=current,
                        closure_method="provider_call_ended",
                        require_evidence=prove,
                    )
                    before = session.events.list_events()
                    self.assertEqual(store.close_credential_custody(**args), expected)
                    self.assertEqual(evidence, [current])
                    self.assertEqual(session.events.list_events(), before)
                    with self.assertRaises(OAuthResourceUseUnavailable):
                        store.close_credential_custody(
                            **(args | {"closure_method": "owner_reconciled"})
                        )
                    with self.assertRaises(OAuthResourceUseUnavailable):
                        store.close_credential_custody(
                            **(
                                args
                                | {
                                    "expected": replace(
                                        current, dispatch_event_id="synthetic-stale-dispatch"
                                    )
                                }
                            )
                        )
                    with self.reopen().session(readonly=True) as foreign:
                        self.assertIsNot(foreign._connection, session._connection)
                        self.assertIsNot(foreign.transactions, session.transactions)
                        with self.assertRaises(TransactionScopeError):
                            foreign.tool_invocations.close_credential_custody(**args)
                # Keep the original native connection alive: only the scope
                # has expired, so a closed-handle error cannot mask this check.
                with self.assertRaises(TransactionScopeError):
                    store.close_credential_custody(**args)
            self.assertEqual(evidence, [current])
            self.assertEqual(self.closure(current), expected)
            self.assertEqual(self.records(), (current,))

    def test_captured_provider_survives_ambient_selection_change(self):
        from branespace.app.runtime.storage import selection as provider_selection

        with self.ready_tool():
            with (
                patch.object(
                    provider_selection,
                    "select_core_storage",
                    side_effect=ValueError("synthetic ambient change"),
                ) as ambient,
                fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen,
            ):
                # Prove the real ambient selector seam is armed, then observe
                # only the public invocation's attempted reselection calls.
                with self.assertRaisesRegex(ValueError, "synthetic ambient change"):
                    provider_selection.select_core_storage(self.home)
                ambient.assert_called_once_with(self.home)
                ambient.reset_mock()
                result = self.invoke()
            ambient.assert_not_called()
            self.assertEqual(len(seen), 1)
            self.assertEqual(result.observation.payload["settlement"], "succeeded")
            self.assertEqual(self.records()[0].settlement["settlement"], "succeeded")

    def test_lost_closure_ack_preserves_canonical_proof_without_replaying_effect(self):
        with self.ready_tool():
            storage_type = type(self.run_storage)
            write, reached, injected = storage_type.write, [], []
            failure = TransactionCommitOutcomeUnknownError(
                "synthetic lost closure acknowledgement"
            )

            @contextmanager
            def uncertain(owner, operation):
                with write(owner, operation) as phase:
                    yield phase
                if owner is self.run_storage and operation == "remote_tool_credential_closure":
                    reached.append(operation)
                    injected.append(failure)
                    raise failure

            response = {
                "content": [{"type": "text", "text": "synthetic remote error"}],
                "isError": True,
            }
            with (
                patch.object(storage_type, "write", uncertain),
                fault_server(self.http, lambda body, _: reply(body, response)) as seen,
            ):
                with self.assertRaises(ToolInvocationOutcomeUnknown):
                    self.invoke()
                current = self.assert_unknown()
                self.assertEqual(reached, ["remote_tool_credential_closure"])
                self.assertEqual(injected, [failure])
                self.assertEqual(len(seen), 1)
            closure = self.closure(current)
            self.assertIsNotNone(closure)
            self.assertEqual(closure["invocation_id"], current.reservation.payload["invocation_id"])
            self.check_use()
            self.assertEqual(self.records(), (current,))


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLOAuthToolTests(NativeOAuthToolContract, unittest.TestCase):
    setUp = SelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen


class MySQLOAuthToolTests(NativeOAuthToolContract, MySQLRestoreFixture):
    fixture_type = MySQLRestoreFixture
    dialect = "mysql"
    setUp = SelectionFixture.native_setup


class OracleOAuthToolTests(NativeOAuthToolContract, OracleRestoreFixture):
    fixture_type = OracleRestoreFixture
    dialect = "oracle"
    setUp = SelectionFixture.native_setup

    def test_custody_receipt_read_owns_one_coherent_snapshot(self):
        with self.ready_tool():
            current = self.unknown_response()
            invocation_id = current.reservation.payload["invocation_id"]
            retired = []
            with (
                self.assertRaisesRegex(
                    TransactionScopeError, r"\AOracle storage cleanup is unconfirmed\.\Z"
                ),
                self.reopen().session(readonly=True) as session,
            ):
                original, observed = type(session.tool_invocations).get, []

                def coherent(store, identity):
                    session.require_coherent_read()
                    observed.append(identity)
                    return original(store, identity)

                with patch.object(type(session.tool_invocations), "get", coherent):
                    receipt = session.tool_invocations.inspect_credential_custody_closure(
                        invocation_id
                    )
                self.assertEqual(receipt["invocation_id"], invocation_id)
                self.assertEqual(observed, [invocation_id])
                self.assertFalse(session.transactions._reading)
                self.assertFalse(session.transactions._observation_retired)
                # Deliberate access outside the closed snapshot retires this
                # Oracle participant; its selected owner must discard the lease.
                with self.assertRaisesRegex(
                    TransactionScopeError, r"\AAn owned Oracle snapshot is required\.\Z"
                ):
                    session.require_coherent_read()
                self.assertTrue(session.transactions._observation_retired)
                retired.append(invocation_id)
            self.assertEqual(retired, [invocation_id])
            self.assertEqual(self.records(), (current,))


class SQLServerOAuthToolTests(NativeOAuthToolContract, SQLServerRestoreFixture):
    fixture_type = SQLServerRestoreFixture
    dialect = "sqlserver"
    setUp = SelectionFixture.native_setup
