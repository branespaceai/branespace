"""Acquisition receipt acknowledgement is independent of worker delivery."""

from __future__ import annotations

import base64
import hashlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.callbacks.computer.execution import (
    artifact_callback,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackIdentity,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.ledger import (
    SequentialAgentModelFactLedgerAdapter,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveLifecycleUnavailable,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRole,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST,
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID,
    ComputerArtifactAcquisitionResponse,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.tools.agent.authority.scopes import (
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
)
from tests.integration.agents.runs.sequential.execution.test_move_lifecycle import (
    _lifecycle_harness,
    _move_metadata,
)


class _Operation:
    def __init__(self):
        self._claimed = self._closed = False
        self.before_response = lambda: None
        self.actions = []

    def acquire(self, **_):
        self._claimed = True
        self.actions.append("read")
        self.before_response()
        content = b"synthetic acquisition"
        return ComputerArtifactAcquisitionResponse(
            {
                "schema_version": 1,
                "outcome": "acquired",
                "artifact": {
                    "display_name": "fixture.txt",
                    "media_type": "text/plain",
                    "size_bytes": len(content),
                    "sha256": "sha256:" + hashlib.sha256(content).hexdigest(),
                    "data_base64": base64.b64encode(content).decode("ascii"),
                },
            }
        )

    def close_pre_effect(self):
        self.actions.append("pre_effect")
        self._closed = True

    def close_settled(self):
        self.actions.append("settled")
        self._closed = True

    def quarantine(self):
        self.actions.append("quarantine")
        self._closed = True


class ArtifactCallbackCleanupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.h = self.enterContext(
            _lifecycle_harness(
                Path(temporary.name), execution_profile=OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE
            )
        )
        metadata = _move_metadata(SequentialMoveRole.COMPUTER_ARTIFACT_ACQUISITION)
        identity = SequentialAgentModelCallbackIdentity(
            **{
                key: metadata[key]
                for key in (
                    "invocation_id",
                    "agent_provider_id",
                    "agent_provider_plugin_id",
                    "binding_digest",
                    "authority_scope_schema_id",
                    "authority_scope_digest",
                    "delegation_id",
                    "delegation_scope_digest",
                    "delegation_revision_at_admission",
                )
            },
            job_id=self.h.owner._job.id,
            run_id=self.h.run_id,
            initiator=AgentRunInitiator.for_local_operator(command_origin="local.cli").payload,
            model_provider_id="ai.example.model.default",
            model_provider_plugin_id="ai.example.model",
            model_id="example-model",
            model_authority_scope_schema_id="model.infer.tools.authority_scope.v1",
            model_authority_scope_digest=metadata["binding_digest"],
            memory_mode="disabled",
            worker_generation_id=str(uuid4()),
            execution_profile=OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
        )
        self.ledger = SequentialAgentModelFactLedgerAdapter(
            transactions=self.h.facts._transactions,
            events=self.h.facts._events,
            relation_writer=self.h.facts._branes,
            relation_store=self.h.facts._relations,
        )
        self.operation = _Operation()
        source = SimpleNamespace(
            binding_digest=metadata["role_binding_digest"],
            projection={
                **{
                    key: metadata[key]
                    for key in (
                        "computer_provider_id",
                        "computer_provider_plugin_id",
                        "resource_reference",
                    )
                },
                "acquisition_provider_id": "ai.example.computer.acquire",
                "acquisition_provider_plugin_id": metadata["computer_provider_plugin_id"],
                "contract_id": COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID,
                "contract_digest": COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST,
            },
            _resource=SimpleNamespace(provider_limits=SimpleNamespace(deadline_milliseconds=1000)),
            prepare=lambda _: self.operation,
        )
        self.callback = artifact_callback.ComputerArtifactAcquisitionCallback(
            source=source,
            approvals=SimpleNamespace(
                review_read=lambda **_: str(uuid4()),
                consume_read=lambda scope, **_: self.ledger.require_active(scope),
                review_disclosure=lambda _: self.fail("No disclosure review after lost delivery"),
            ),
            model=SimpleNamespace(
                _ledger=self.ledger,
                _transactions=self.h.facts._transactions,
                _bound=SimpleNamespace(identity=identity, require_current=lambda scope: None),
            ),
            live=SimpleNamespace(
                read_current_boundary=lambda scope, _: self.ledger.require_active(scope),
                require_callback_delegation_revision=lambda **_: 1,
                _turn_cancellation_requested=lambda: False,
            ),
            lifecycle=self.h.owner,
        )
        self.callback.custody = SimpleNamespace(
            maximum_acquisition_bytes=1024,
            admit_acquired=lambda **_: self.fail("No artifact release after lost delivery"),
        )
        self.facts = None
        factory = artifact_callback.ComputerArtifactFacts

        def capture(**values):
            self.facts = factory(**values)
            return self.facts

        self.enterContext(patch.object(artifact_callback, "ComputerArtifactFacts", capture))

    def invoke(self):
        return self.callback.invoke({"schema_version": 1, "path": "/synthetic/fixture.txt"})

    def test_cancellation_after_read_releases_known_settlement_without_delivery(self):
        self.operation.before_response = self.h.owner.revoke_for_cancellation
        with self.assertRaises(SequentialMoveLifecycleUnavailable):
            self.invoke()
        self.assertEqual(self.operation.actions, ["read", "settled"])
        self.assertTrue(self.facts.settlement_acknowledged)
        self.assertEqual(self.callback._facts, {})
        (move,) = self.h.runtime_store.list_moves_for_run(self.h.run_id)
        self.assertEqual(move.state, MoveState.COMPLETED)
        self.assertFalse(self.h.owner.freeze().outcome_unknown)

    def test_delivery_revocation_does_not_quarantine_a_known_settlement(self):
        self.operation.before_response = lambda: setattr(self.h.session, "current", False)
        with self.assertRaises(SequentialMoveLifecycleUnavailable):
            self.invoke()
        self.assertEqual(self.operation.actions, ["read", "settled"])
        self.assertTrue(self.facts.settlement_acknowledged)
        self.assertEqual(self.callback._facts, {})

    def test_missing_terminal_readback_keeps_quarantine_and_stops_without_retry(self):
        get_relation = self.h.facts._relations.get_relation
        with (
            patch.object(
                self.h.facts._relations,
                "get_relation",
                side_effect=lambda key: (
                    get_relation(key) if self.h.connection.in_transaction else None
                ),
            ),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(self.operation.actions, ["read", "quarantine"])
        self.assertFalse(self.facts.settlement_acknowledged)
        self.assertIsNotNone(self.facts.terminal)
        (move,) = self.h.runtime_store.list_moves_for_run(self.h.run_id)
        self.assertEqual(move.state, MoveState.COMPLETED)
        self.assertTrue(self.h.owner.freeze().outcome_unknown)
