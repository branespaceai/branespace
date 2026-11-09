"""Public/static MCP dispatch, currentness and uncertainty on each selected store."""

import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch

from branespace.app.services.agents.tools.authority.admission import FunctionToolAdmissionError
from branespace.app.services.agents.tools.execution.custody import ToolCustodyError
from branespace.app.services.agents.tools.execution.local import ToolInvocationOutcomeUnknown
from branespace.app.services.governance.connections.execution.tools import (
    RemoteToolExecutionUnavailable,
    RemoteToolSettlementUnavailable,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.tools.remote.recipient_acceptance import (
    static_mcp_recipient_acceptance_id,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.remote_storage import fixture
from tests.support.extensions.mcp_gateway import fault_server, reply


class SelectedRemoteContract(fixture.RemoteExecutionFixture):
    def recipient(self):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            return reader.recipient_acceptance.get(static_mcp_recipient_acceptance_id(**self.query))

    def assert_unknown(self):
        (record,) = self.records()
        self.assertIsNotNone(record.dispatch)
        self.assertIsNone(record.settlement)
        self.assertEqual(record.move.state, MoveState.RUNNING)
        with self.assertRaises(ToolCustodyError):
            self.custody.transcript_handle()
        with self.assertRaises(RemoteToolExecutionUnavailable):
            self.invoke()
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            failure = reader.operational_failures.get_active(
                "mcp:" + record.reservation.payload["invocation_id"]
            )
            self.assertIsNotNone(failure)
            self.assertEqual(failure.observation.outcome, "outcome_unknown")
        return record

    def revoke_leaf(self):
        capability, risk, scope = self.grant_rows()[1]
        with self.reopen().session() as writer:
            ScopedPermissionGrantService(
                grants=writer.scoped_permissions, events=writer.events, transactions=writer
            ).revoke(
                caller_plugin_id=self.outer.payload["agent_provider_plugin_id"],
                capability_name=capability,
                risk_class=risk,
                authority_scope_schema_id=scope.schema_id,
                authority_scope_digest=scope.digest,
                actor_id="fixture.operator",
            )

    def test_real_gateway_commits_marker_before_bytes_and_reopens_settlement(self):
        self.arrange()
        self.prepare_execution()

        def behavior(body, _):
            self.assertEqual(body["method"], "tools/call")
            (record,) = self.records()
            self.assertIsNotNone(record.dispatch)
            self.assertIsNone(record.settlement)
            return reply(body, {"content": [{"type": "text", "text": "private-result-marker"}]})

        with fault_server(self.http, behavior) as seen:
            result = self.invoke()
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        (record,) = self.records()
        self.assertEqual(record.move.state, MoveState.COMPLETED)
        self.assertEqual(record.settlement["effect_certainty"], "confirmed")
        with self.run_storage.write("fixture_model_release") as phase:
            self.gate.require_model_release(
                phase=phase, scope=phase.scope,
                source_binding_digests=self.custody.result_source_binding_digests(),
            )
        exchange = self.custody.release_for_model(
            self.custody.transcript_handle(),
            model_scope=self.gate.model_scope,
            source_scopes=self.gate.agent_use_scopes,
            model_call_ordinal=1,
            deadline=self.deadline,
            now=self.issued,
        )
        self.assertEqual(exchange[-1]["text_content"], "private-result-marker")
        self.revoke_leaf()
        with (
            self.run_storage.write("fixture_model_release_revoked") as phase,
            self.assertRaises(FunctionToolAdmissionError),
        ):
            self.gate.require_model_release(
                phase=phase, scope=phase.scope,
                source_binding_digests=self.custody.result_source_binding_digests(),
            )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            facts = repr(reader.events.list_events())
            self.assertNotIn("private-request-marker", facts)
            self.assertNotIn("private-result-marker", facts)
            self.assertEqual(
                reader.tool_invocations.get(record.reservation.payload["invocation_id"]), record
            )

    def test_static_credential_release_is_after_marker_and_outside_any_transaction(self):
        from branespace.data_layer.transactions.connections import ConnectionOwner

        self.arrange(static=True)
        self.prepare_execution()
        read = self.vault.read_secret
        original = ConnectionOwner.lease
        owners = set()

        def observed(owner, *args, **kwargs):
            owners.add(owner)
            return original(owner, *args, **kwargs)

        def require_released():
            self.assertTrue(owners)
            self.assertFalse(
                [owner for owner in tuple(owners) if owner.state().active],
                "Core storage lease overlaps external access",
            )

        def checked_read(reference):
            require_released()
            self.assertTrue(self.executor._live._acknowledged)
            self.assertIsNotNone(self.records()[0].dispatch)
            require_released()
            return read(reference)

        def behavior(body, headers):
            require_released()
            self.assertEqual(headers["Authorization"], "Bearer " + fixture.TOKEN)
            return reply(body, {"content": [{"type": "text", "text": "synthetic result"}]})

        with (
            patch.object(ConnectionOwner, "lease", observed),
            patch.object(self.vault, "read_secret", checked_read),
            fault_server(self.http, behavior) as seen,
        ):
            with (
                self.provider.session(readonly=True),
                self.assertRaisesRegex(AssertionError, "Core storage lease"),
            ):
                require_released()
            result = self.invoke()
        require_released()
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        self.assertEqual(self.vault.read_refs, [fixture.REFERENCE, fixture.REFERENCE])
        self.assertEqual(self.recipient().payload["state"], "accepted")
        (record,) = self.records()
        self.assertRegex(record.settlement["response_admission_digest"], r"^sha256:[0-9a-f]{64}$")
        with self.reopen().session(readonly=True) as reader:
            self.assertNotIn(fixture.TOKEN, repr(reader.events.list_events()))

    def test_reflected_static_credential_invalidates_recipient_without_fabricating_settlement(self):
        self.arrange(static=True)
        self.prepare_execution()
        with (
            fault_server(
                self.http,
                lambda body, _: reply(body, {"content": [{"type": "text", "text": fixture.TOKEN}]}),
            ) as seen,
            self.assertRaisesRegex(ToolInvocationOutcomeUnknown, "credential_reflection_blocked"),
        ):
            self.invoke()
        self.assertEqual(len(seen), 1)
        self.assertEqual(self.recipient().payload["state"], "invalidated")
        self.assert_unknown()
        with self.reopen().session(readonly=True) as reader:
            self.assertNotIn(fixture.TOKEN, repr(reader.events.list_events()))

    def test_failed_recipient_invalidation_keeps_dispatch_unknown_and_closes_custody(self):
        self.arrange(static=True)
        self.prepare_execution()
        transaction, failed = self.journal._transaction, []

        def unavailable(**_):
            failed.append(True)
            raise ValueError("synthetic unavailable")

        @contextmanager
        def writer(operation="tool_invocation"):
            with transaction(operation) as phase:
                if operation != "remote_tool_recipient_rejection":
                    yield phase
                    return
                with patch.object(
                    phase.session.recipient_acceptance, "invalidate", side_effect=unavailable
                ):
                    yield phase

        with (
            patch.object(self.journal, "_transaction", writer),
            fault_server(
                self.http,
                lambda body, _: reply(body, {"content": [{"type": "text", "text": fixture.TOKEN}]}),
            ) as seen,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(failed, [True])
        self.assertEqual(len(seen), 1)
        self.assertEqual(self.recipient().payload["state"], "accepted")
        self.assertTrue(self.discovery._closed.is_set())
        self.assert_unknown()

    def test_lost_invalidation_readback_retains_the_fence_and_unknown_dispatch(self):
        self.arrange(static=True)
        self.prepare_execution()
        read, lost = type(self.run_storage).read, []

        @contextmanager
        def reader(storage, operation):
            with read(storage, operation) as phase:
                if (
                    storage is not self.run_storage
                    or operation != "remote_tool_recipient_rejection_readback"
                ):
                    yield phase
                    return
                get = phase.session.recipient_acceptance.get

                def lose_readback(identity):
                    result = get(identity)
                    if (
                        not lost
                        and result is not None
                        and result.payload["state"] == "invalidated"
                    ):
                        lost.append(True)
                        raise ValueError("synthetic lost invalidation readback")
                    return result

                with patch.object(phase.session.recipient_acceptance, "get", lose_readback):
                    yield phase

        with (
            patch.object(type(self.run_storage), "read", reader),
            fault_server(
                self.http,
                lambda body, _: reply(body, {"content": [{"type": "text", "text": fixture.TOKEN}]}),
            ) as seen,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(lost, [True])
        self.assertEqual(len(seen), 1)
        self.assertEqual(self.recipient().payload["state"], "invalidated")
        self.assertTrue(self.discovery._closed.is_set())
        self.assert_unknown()

    def test_admission_sees_recipient_invalidation_in_the_same_uncommitted_writer(self):
        self.arrange(static=True)
        self.prepare_execution()
        accepted = self.recipient()
        with self.run_storage.write("fixture_recipient_invalidation") as phase:
            phase.session.recipient_acceptance.invalidate(scope=phase.scope, expected=accepted)
            with self.assertRaises(FunctionToolAdmissionError):
                self.gate.require_model_release(
                    phase=phase, scope=phase.scope,
                    source_binding_digests=(self.bindings.bindings[0].digest,),
                )
        self.assertEqual(self.records(), ())
        self.assertEqual(self.recipient().payload["state"], "invalidated")

    def test_lost_dispatch_commit_ack_sends_no_bytes_and_releases_no_credential(self):
        self.arrange(static=True)
        self.prepare_execution()
        transaction = self.journal._transaction
        lost = []

        @contextmanager
        def fail_dispatch_ack(operation="tool_invocation"):
            with transaction(operation) as phase:
                yield phase
                rows = phase.session.tool_invocations.list_for_run(self.parents["run_id"])
                dispatched = rows and rows[0].dispatch is not None
            if dispatched and not lost:
                lost.append(True)
                raise TransactionCommitOutcomeUnknownError("synthetic acknowledgement loss")

        with (
            patch.object(self.journal, "_transaction", fail_dispatch_ack),
            fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(lost, [True])
        self.assertEqual(seen, [])
        self.assertEqual(self.vault.read_refs, [fixture.REFERENCE])
        self.assert_unknown()

    def test_revocation_after_marker_prevents_credential_and_network_release(self):
        self.arrange(static=True)
        self.prepare_execution()
        mark = self.executor._mark

        def revoke(context):
            cutoff = mark(context)
            self.revoke_leaf()
            return cutoff

        with (
            patch.object(self.executor, "_mark", revoke),
            fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(seen, [])
        self.assertEqual(self.vault.read_refs, [fixture.REFERENCE])
        self.assert_unknown()

    def test_response_then_lost_settlement_ack_never_releases_or_retries_the_result(self):
        self.arrange()
        self.prepare_execution()
        read = self.journal._read_record
        lost = []

        def fail_readback(identity, **kwargs):
            record = read(identity, **kwargs)
            if (
                record is not None
                and record.settlement is not None
                and kwargs.get("phase") is None
                and not lost
            ):
                lost.append(True)
                raise RuntimeError("synthetic lost readback")
            return record

        with (
            patch.object(self.journal, "_read_record", fail_readback),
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

    def test_correlated_remote_error_preserves_unknown_and_does_not_replay(self):
        self.arrange()
        self.prepare_execution()
        with (
            fault_server(
                self.http,
                lambda body, _: reply(
                    body,
                    {"isError": True, "content": [{"type": "text", "text": "synthetic error"}]},
                ),
            ) as seen,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(len(seen), 1)
        self.assert_unknown()

    def test_mixed_catalog_journal_participant_is_rejected_before_reservation(self):
        self.arrange()
        self.prepare_execution()
        transaction, swapped = self.journal._transaction, []

        @contextmanager
        def writer(operation="tool_invocation"):
            with transaction(operation) as phase:
                if operation != "tool_reservation":
                    yield phase
                    return
                with patch.object(phase.session, "catalog_operations", other.catalog_operations):
                    swapped.append(True)
                    yield phase

        with (
            self.reopen().session() as other,
            patch.object(self.journal, "_transaction", writer),
            fault_server(self.http, lambda body, _: reply(body, {"content": []})) as seen,
            self.assertRaises(TransactionScopeError),
        ):
            self.invoke()
        self.assertEqual(swapped, [True])
        self.assertEqual(seen, [])
        self.assertEqual(self.records(), ())

    def test_remote_publication_from_another_history_cannot_authorize(self):
        self.arrange()
        self.prepare_execution()
        runtime = self.profile.agent.generation
        publication = runtime._publication_metadata
        object.__setattr__(runtime, "_publication_metadata", replace(publication, history=None))
        try:
            with (
                self.run_storage.write("fixture_remote_publication") as phase,
                self.assertRaisesRegex(FunctionToolAdmissionError, "tool_remote_storage_mismatch"),
            ):
                self.gate.require_model_release(
                    phase=phase, scope=phase.scope,
                    source_binding_digests=(self.bindings.bindings[0].digest,),
                )
        finally:
            object.__setattr__(runtime, "_publication_metadata", publication)
        self.assertEqual(self.records(), ())


class SQLiteRemoteExecutionTests(SelectedRemoteContract, unittest.TestCase):
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLRemoteExecutionTests(SelectedRemoteContract, unittest.TestCase):
    setUp = test_profile.PostgreSQLProfileTests.setUp
    reopen = test_profile.PostgreSQLProfileTests.reopen
