"""Catalog expiry cannot erase an already settled, still-authorized tool result.

The staged gateway, canonical grants and result custody are real. Model output
and remote replies use deterministic fixtures; no external service is called.
"""

from __future__ import annotations

import base64
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.tools.artifact_approvals.owner import (
    ComputerArtifactApprovalOwner,
)
from branespace.app.services.agents.tools.authority.admission import FunctionToolAdmissionError
from branespace.app.services.agents.tools.execution.custody import ToolCustodyError
from branespace.app.services.governance.connections.catalog.bindings import (
    RemoteFunctionToolUnavailable,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.data_layer.sqlite.governance.connections.recipient_acceptance import (
    SQLiteRecipientAcceptanceStore,
)
from branespace.kernel.domain.computer.resources.artifact_approvals import (
    computer_artifact_read_digest,
)
from tests.integration.agents.function_tools.execution import test_remote as fixture
from tests.support.extensions.mcp_gateway import fault_server, reply

_RESULT = "Synthetic result retained after catalog readiness expires."
_CATALOG = "branespace.app.services.governance.connections.catalog."


def _fixture(owner, *, authenticated=False):
    current = fixture.RemoteFunctionToolExecutionTests()
    owner.addCleanup(current.doCleanups)
    current.setUp(remote_only=True, static_bearer=authenticated)
    return current


def _settle(owner, current, *, authenticated=False):
    command = current.proposal(index=0)
    with ExitStack() as stack:
        if authenticated:
            stack.enter_context(
                patch(
                    "branespace.app.services.governance.connections.execution.credentials."
                    "default_secret_vault_registry",
                    return_value=current.base.vault,
                )
            )
        seen = stack.enter_context(
            fault_server(
                current.base.http,
                lambda body, _: reply(body, {"content": [{"type": "text", "text": _RESULT}]}),
            )
        )
        result = current.executor.invoke(**command)
    owner.assertEqual(len(seen), 1)
    owner.assertEqual(result.observation.payload["settlement"], "succeeded")
    sources = current.harness.custody.result_source_binding_digests()
    owner.assertEqual(len(sources), 1)
    return current.harness.admission._remote_tools[sources[0]]


@contextmanager
def _expired_catalog(source):
    # Replace only catalog-owned clock references, leaving model deadlines,
    # presenter lifetime and canonical grant clocks on actual time.
    clock = SimpleNamespace(
        monotonic_ns=lambda: source._cutoff_ns + 1,
        time_ns=lambda: (source._expires_at_epoch_ms + 1) * 1_000_000,
    )
    with (
        patch(_CATALOG + "bindings.time", clock),
        patch(_CATALOG + "saved_observations.time", clock),
        patch("socket.getaddrinfo", side_effect=AssertionError("result release did network work")),
        patch.object(
            source._catalog, "discover", side_effect=AssertionError("catalog rediscovery")
        ),
    ):
        yield


class RetainedRemoteResultLifetimeTests(TestCase):
    def setUp(self):
        self.f = _fixture(self)
        self.h = self.f.harness
        self.source = _settle(self, self.f)

    def test_expired_catalog_keeps_admitted_run_and_retained_result_authority(self):
        self.h.set_response(
            {
                "schema_version": 1,
                "response_kind": "assistant",
                "assistant_text": "The retained result is sufficient.",
                "stop_reason": "complete",
            }
        )
        before = len(
            self.h.events.list_events_by_type(
                event_types=("kernel.agent_tool.invocation.dispatch_started",)
            )
        )
        with _expired_catalog(self.source):
            with self.assertRaises(RemoteFunctionToolUnavailable):
                self.source.require_current()
            with self.h.run_storage.write("fixture_admitted_run") as phase:
                self.h.admission.require_current(phase.scope, self.f.approved, phase=phase)
            with self.h.run_storage.read("fixture_model_release") as phase:
                self.h.bound.require_current(phase)
            self.h.invoke()
        self.assertEqual(len(self.h.requests()), 2)
        self.assertEqual(self.h.requests()[-1]["tool_exchange"][-1]["text_content"], _RESULT)
        self.assertEqual(
            len(
                self.h.events.list_events_by_type(
                    event_types=("kernel.agent_tool.invocation.dispatch_started",)
                )
            ),
            before,
        )
        self.assertNotIn(_RESULT, repr(self.h.events.list_events()))

    def test_expired_result_source_still_requires_its_exact_leaf_grant(self):
        self.f.revoke(authority=self.f.leaves[0])
        self._assert_release_denied()

    def test_expired_result_source_still_requires_its_exact_agent_use_grant(self):
        self.f.revoke("agent.run.tool_use", self.h.admission.agent_use_scopes[0])
        self._assert_release_denied()

    def test_expired_result_source_rejects_a_substituted_observation_or_readiness_revision(self):
        key = self.source.binding.digest
        for changes in (
            {"_operation_id": str(uuid4())},
            {"_readiness_revision": self.source._readiness_revision + 1},
        ):
            with self.subTest(changes=changes):
                self.h.admission._remote_tools[key] = replace(self.source, **changes)
                try:
                    self._assert_release_denied()
                finally:
                    self.h.admission._remote_tools[key] = self.source

    def _assert_release_denied(self):
        with (
            _expired_catalog(self.source),
            self.h.run_storage.read("fixture_model_release") as phase,
            self.assertRaises(FunctionToolAdmissionError),
        ):
            self.h.bound.require_current(phase)
        self.assertEqual(len(self.h.requests()), 1)

    def test_expired_catalog_does_not_invalidate_a_pending_computer_read_approval(self):
        owner = self._approval_owner()
        operation_id, source_digest = str(uuid4()), "sha256:" + "a" * 64
        review = owner.prepare(
            stage="read",
            operation_id=operation_id,
            request_digest=computer_artifact_read_digest(
                operation_id, source_digest, "/synthetic/example.png"
            ),
            rendering="Read the explicitly selected synthetic file?",
        )
        self.assertEqual(owner.refresh().payload["state"], "prepared")
        with _expired_catalog(self.source):
            self.assertEqual(owner.refresh().payload["state"], "prepared")
        self.assertEqual(
            owner.refresh().payload["approval_id"], review.approval.payload["approval_id"]
        )
        self.assertGreater(
            review.approval.payload["deadline"], datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        )

    def _approval_owner(self):
        now = datetime.now(UTC).replace(microsecond=0)
        host, worker, challenge = (str(uuid4()) for _ in range(3))
        origin = "http://127.0.0.1:8766"
        handoff = base64.urlsafe_b64encode(b"h" * 32).rstrip(b"=").decode()
        registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=host,
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=f"app_home:{self.h.home}",
            handoff_code=handoff,
        )
        self.addCleanup(registry.close)
        parent = registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=handoff),
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=f"app_home:{self.h.home}",
            host_generation_id=host,
        )
        binding = registry.resolve_session(
            presenter_session_id=parent.presenter_session_id,
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=f"app_home:{self.h.home}",
            host_generation_id=host,
        )
        session = registry.issue_tool_operation_session(
            parent=binding,
            job_id=self.h.job.id,
            expires_at=(now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        owner = ComputerArtifactApprovalOwner(
            job_id=self.h.job.id,
            run_id=self.h.run.id,
            worker_generation=worker,
            challenge_id=challenge,
            host_generation_id=host,
            presenters=registry,
            presenter_session_id=session.presenter_session_id,
            require_current=lambda scope, *, phase: self.h.bound.require_current(phase),
            source_binding_digest="sha256:" + "a" * 64,
            computer_label="Synthetic computer",
            destination_model={
                "provider_plugin_id": self.h.identity.model_provider_plugin_id,
                "provider_id": self.h.identity.model_provider_id,
                "model_id": self.h.identity.model_id,
                "authority_scope_schema_id": self.h.scope.schema_id,
                "authority_scope_digest": self.h.scope.digest,
            },
            storage=self.h.run_storage,
            expected_history=self.h.history,
        )
        self.addCleanup(owner.close)
        return owner


class AuthenticatedRetainedResultLifetimeTests(TestCase):
    def test_expired_result_source_still_requires_current_recipient_acceptance(self):
        current = _fixture(self, authenticated=True)
        h = current.harness
        source = _settle(self, current, authenticated=True)
        with _expired_catalog(source), h.run_storage.read("fixture_model_release") as phase:
            h.bound.require_current(phase)
        observed = current.base.catalog._observations[current.base.observation.operation_id]
        expected = observed.requirement.recipient.record
        store = SQLiteRecipientAcceptanceStore(h.connection, transactions=h.transactions)
        accepted = store.get(expected.payload["acceptance_id"])
        self.assertEqual(accepted.payload["state"], "accepted")
        with h.transactions.transaction() as scope:
            store.invalidate(scope=scope, expected=accepted)
        with (
            _expired_catalog(source),
            h.run_storage.read("fixture_model_release") as phase,
            self.assertRaises(FunctionToolAdmissionError),
        ):
            h.bound.require_current(phase)
        self.assertEqual(len(h.requests()), 1)


class UnconfirmedResultLifetimeTests(TestCase):
    def test_catalog_expiry_cannot_resurrect_a_result_without_settlement_acknowledgement(self):
        current = _fixture(self)
        # The existing deterministic fault commits settlement, then loses its
        # readback. Custody must remain closed even though provider bytes arrived.
        current.test_successful_response_with_lost_settlement_ack_is_not_released_or_replayed()
        h = current.harness
        source = h.admission._remote_tools[h.bindings.bindings[1].digest]
        before = h.events.list_events()
        with _expired_catalog(source):
            with self.assertRaises(ToolCustodyError):
                h.custody.result_source_binding_digests()
            with self.assertRaises(ToolCustodyError):
                h.custody.transcript_handle()
        self.assertEqual(h.events.list_events(), before)
        self.assertEqual(len(h.requests()), 1)
