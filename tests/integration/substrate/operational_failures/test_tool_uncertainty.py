"""Real MCP uncertainty feeds global status without replay or false settlement."""

import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.tools.execution.local import (
    ToolInvocationOutcomeUnknown,
)
from branespace.app.services.governance.connections.execution.tools import (
    RemoteToolSettlementUnavailable,
)
from branespace.app.services.operational_failures.commands import service_for_session
from branespace.app.services.operational_failures.recovery import OperationalRecovery
from branespace.app.services.operational_failures.uncertainty import (
    inspect_tool_outcome,
    report_unknown_tool,
    tool_recovery_binding,
)
from branespace.kernel.domain.governance.agent_run_policy import (
    AgentRunPolicy,
    AgentRunPolicySnapshot,
)
from branespace.kernel.domain.substrate.branes import RelationTargetType
from tests.integration.agents.function_tools.execution import (
    test_remote as remote_fixtures,
)
from tests.support.extensions.mcp_gateway import fault_server, reply
from tests.support.substrate.home import sqlite_storage_provider


class ToolOperationalFailureTests(unittest.TestCase):
    def setUp(self):
        base = remote_fixtures.remote_fixture.RemoteFunctionToolPreparationTests()
        self.addCleanup(base.doCleanups)
        base.setUp(model_policy=AgentRunPolicySnapshot(None, AgentRunPolicy()))
        self.fixture = remote_fixtures.RemoteFunctionToolExecutionTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp(base=base, selected_storage=True)
        self.h = self.fixture.harness
        self.storage = self.fixture.persistence["storage"]
        self.history = self.fixture.persistence["expected_history"]

    def failures(self):
        with self.storage.read("fixture_operational_failures") as phase:
            service, _, _ = service_for_session(phase.session, expected_history=self.history)
            return service.list_active_failures()

    def inspect(self, failure, action):
        with self.storage.read("fixture_operational_inspection") as phase:
            return inspect_tool_outcome(
                journal=phase.session.tool_invocations, failure=failure, action=action
            )

    def unknown(self):
        command = self.fixture.proposal()
        with (
            fault_server(
                self.fixture.base.http,
                lambda body, _: reply(
                    body,
                    {"isError": True, "content": [{"type": "text", "text": "private-error"}]},
                ),
            ) as seen,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            self.fixture.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        self.fixture.assert_unknown_prefix(command)
        failures = self.failures()
        self.assertEqual(len(failures), 1)
        return failures[0]

    def test_unknown_is_durable_deduplicated_and_exact_inspection_stays_inconclusive(self):
        failure = self.unknown()
        record = self.fixture.invocation()
        invocation_id = record.reservation.payload["invocation_id"]
        self.assertEqual(failure.observation.scope_id, invocation_id)
        self.assertEqual(failure.observation.outcome, "outcome_unknown")
        references = {(item.target_type, item.target_id) for item in failure.observation.evidence}
        self.assertIn((RelationTargetType.JOB, self.h.job.id), references)
        self.assertIn((RelationTargetType.RUN, self.h.run.id), references)
        self.assertIn((RelationTargetType.MOVE, record.move.id), references)
        self.assertNotIn("private-error", repr(self.h.events.list_events()))

        again = report_unknown_tool(
            home=self.h.home,
            storage_provider=self.storage.provider,
            expected_history=self.history,
            invocation_id=invocation_id,
        )
        self.assertEqual(again, failure)
        before = self.h.events.list_events()
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("inspection attempted network")),
            patch.object(
                self.fixture.executor, "invoke", side_effect=AssertionError("inspection replayed")
            ),
        ):
            resolved, evidence = self.inspect(failure, failure.observation.actions[0])
        self.assertFalse(resolved)
        self.assertEqual(evidence, failure.observation.evidence)
        self.assertEqual(self.h.events.list_events(), before)
        self.assertIsNone(self.fixture.invocation().settlement)
        with (
            sqlite_storage_provider(self.h.home).session(readonly=True) as reopened,
            reopened.read_snapshot(),
        ):
            fresh, _, _ = service_for_session(reopened, expected_history=self.history)
            self.assertEqual(fresh.list_active_failures(), (failure,))
        recovery = OperationalRecovery(
            storage_provider=sqlite_storage_provider(self.h.home),
            home=self.h.home,
            mounted_runtime=self.h.mounted,
            plugin_source_roots=(self.h.root,),
        )
        with patch("socket.getaddrinfo", side_effect=AssertionError("recovery attempted network")):
            result = recovery.recover(
                failure_id=failure.failure_id,
                expected_revision=failure.revision,
                action_id=failure.actions[0].action_id,
                request_id=str(uuid4()),
            )
        self.assertFalse(result.resolved)
        self.assertTrue(result.failure.active)
        self.assertEqual(result.failure.last_request.status, "inconclusive")
        self.assertEqual(self.fixture.invocation(), record)

    def test_changed_binding_or_target_cannot_supply_a_resolution(self):
        failure = self.unknown()
        action = failure.observation.actions[0]
        provider = self.fixture.invocation().reservation.approval.payload["provider"]
        with self.storage.read("fixture_operational_binding") as phase:
            self.assertEqual(
                tool_recovery_binding(journal=phase.session.tool_invocations, action=action),
                (
                    provider["provider_plugin_id"],
                    provider["activated_manifest_digest"],
                    provider["runtime_artifact_revision"],
                ),
            )
        for changed in (
            replace(action, binding_id="f" * 64),
            replace(action, target_id=str(uuid4())),
            replace(action, plugin_id="other.plugin"),
        ):
            with self.subTest(action=changed), self.assertRaises(ValueError):
                self.inspect(failure, changed)
        self.assertEqual(self.failures(), (failure,))
        self.assertIsNone(self.fixture.invocation().settlement)

    def test_lost_settlement_ack_resolves_from_canonical_proof_without_replay(self):
        failure = self._lost_settlement_ack()
        action = failure.observation.actions[0]
        invocation = self.fixture.invocation()
        before = self.h.events.list_events()
        with patch(
            "socket.getaddrinfo", side_effect=AssertionError("inspection attempted network")
        ):
            resolved, evidence = self.inspect(failure, action)
        self.assertTrue(resolved)
        self.assertEqual(self.h.events.list_events(), before)
        self.assertNotIn("private-result", repr(before))
        recovery = OperationalRecovery(
            storage_provider=sqlite_storage_provider(self.h.home),
            home=self.h.home,
            mounted_runtime=self.h.mounted,
            plugin_source_roots=(self.h.root,),
        )
        values = dict(
            failure_id=failure.failure_id,
            expected_revision=failure.revision,
            action_id=action.action_id,
            request_id=str(uuid4()),
        )
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("recovery attempted network")),
            patch.object(recovery, "_execute", wraps=recovery._execute) as execute,
        ):
            result = recovery.recover(**values)
            again = recovery.recover(**values)
        self.assertTrue(result.resolved)
        self.assertFalse(result.failure.active)
        self.assertEqual(result.failure.last_request.evidence, evidence)
        self.assertEqual(again.failure, result.failure)
        self.assertEqual(again.resolved, result.resolved)
        self.assertEqual(again.resolution_event_id, result.resolution_event_id)
        self.assertEqual(execute.call_count, 1)
        self.assertEqual(self.failures(), ())
        self.assertEqual(self.fixture.invocation(), invocation)

    def _lost_settlement_ack(self):
        command = self.fixture.proposal()
        original = self.fixture.journal._read_record
        lost = []

        def lose_ack(identity, **kwargs):
            record = original(identity, **kwargs)
            if record.settlement is not None and kwargs.get("phase") is None and not lost:
                lost.append(True)
                raise RuntimeError("synthetic lost settlement readback")
            return record

        with (
            fault_server(
                self.fixture.base.http,
                lambda body, _: reply(
                    body, {"content": [{"type": "text", "text": "private-result"}]}
                ),
            ) as seen,
            patch.object(self.fixture.journal, "_read_record", side_effect=lose_ack),
            self.assertRaises(RemoteToolSettlementUnavailable),
        ):
            self.fixture.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        self.assertEqual(lost, [True])
        (failure,) = self.failures()
        return failure

    def _retained_request(self, failure, *, unknown=False):
        values = dict(
            failure_id=failure.failure_id,
            expected_revision=failure.revision,
            action_id=failure.actions[0].action_id,
            request_id=str(uuid4()),
        )
        with (
            self.storage.provider.phase_session(expected_history=self.history) as owner,
            owner.transaction() as (session, scope),
        ):
            service, _, _ = service_for_session(session, expected_history=self.history)
            service.request_recovery(
                **values, operation_id=failure.actions[0].target_id, scope=scope
            )
            if unknown:
                service.record_recovery_result(
                    request_id=values["request_id"],
                    status="outcome_unknown",
                    evidence=failure.evidence,
                    scope=scope,
                )
        return values

    def _check_retained(self, failure, values):
        recovery = OperationalRecovery(
            storage_provider=sqlite_storage_provider(self.h.home),
            home=self.h.home,
            mounted_runtime=self.h.mounted,
            plugin_source_roots=(self.h.root,),
        )
        invocation = self.fixture.invocation()
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("recovery attempted network")),
            patch.object(recovery, "_execute", side_effect=AssertionError("replayed recovery")),
        ):
            result = recovery.recover(**values)
            again = recovery.recover(**values)
        self.assertEqual(again.failure, result.failure)
        self.assertEqual(again.resolved, result.resolved)
        self.assertEqual(again.resolution_event_id, result.resolution_event_id)
        self.assertEqual(self.fixture.invocation(), invocation)
        self.assertEqual(result.failure.last_request.request_id, values["request_id"])
        return result

    def test_pending_recovery_inspection_resolves_from_retained_proof_without_replay(self):
        failure = self._lost_settlement_ack()
        result = self._check_retained(failure, self._retained_request(failure))
        self.assertTrue(result.resolved)
        self.assertFalse(result.failure.active)

    def test_uncertain_recovery_inspection_resolves_same_request_from_retained_proof(self):
        failure = self._lost_settlement_ack()
        result = self._check_retained(failure, self._retained_request(failure, unknown=True))
        self.assertTrue(result.resolved)
        self.assertFalse(result.failure.active)
        with (
            self.storage.provider.phase_session(expected_history=self.history) as owner,
            owner.transaction() as (session, _),
        ):
            session.operational_failures.rebuild()
        with self.storage.read("fixture_operational_rebuilt") as phase:
            self.assertEqual(
                phase.session.operational_failures.get(failure.failure_id), result.failure
            )

    def test_pending_recovery_without_proof_stays_pending_without_replay(self):
        failure = self.unknown()
        result = self._check_retained(failure, self._retained_request(failure))
        self.assertFalse(result.resolved)
        self.assertTrue(result.failure.active)
        self.assertEqual(result.failure.last_request.status, "pending")

    def test_uncertain_recovery_without_proof_stays_unknown_without_replay(self):
        failure = self.unknown()
        result = self._check_retained(failure, self._retained_request(failure, unknown=True))
        self.assertFalse(result.resolved)
        self.assertTrue(result.failure.active)
        self.assertEqual(result.failure.last_request.status, "outcome_unknown")


class CredentialClosureOperationalFailureTests(unittest.TestCase):
    def test_proved_credential_cleanup_does_not_resolve_unknown_remote_effect(self):
        fixture = remote_fixtures.OAuthRemoteCustodyClosureTests()
        self.addCleanup(fixture.doCleanups)
        command = fixture.prepare(selected_storage=True)
        with (
            fault_server(
                fixture.oauth.http, lambda body, _: (200, "application/json", b'{"jsonrpc":', [])
            ) as seen,
            self.assertRaises(ToolInvocationOutcomeUnknown),
        ):
            fixture.f.executor.invoke(**command)
        self.assertEqual(len(seen), 1)
        fixture.require_closed_without_settlement(command)
        storage = fixture.f.persistence["storage"]
        with storage.read("fixture_operational_credential_closure") as phase:
            service, _, _ = service_for_session(
                phase.session, expected_history=fixture.f.persistence["expected_history"]
            )
            (failure,) = service.list_active_failures()
            resolved, _ = inspect_tool_outcome(
                journal=phase.session.tool_invocations,
                failure=failure,
                action=failure.observation.actions[0],
            )
            self.assertFalse(resolved)
            self.assertEqual(service.list_active_failures(), (failure,))
