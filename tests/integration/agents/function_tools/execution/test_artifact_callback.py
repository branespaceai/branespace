"""Acquisition receipt acknowledgement is independent of worker delivery."""

from __future__ import annotations

import base64
import hashlib
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution import (
    artifact_callback,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackIdentity,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.ledger import (
    SequentialAgentModelFactLedgerAdapter,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle import (
    SequentialAgentMoveLifecycleOwner,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveLifecycleUnavailable,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRole,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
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
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.agents.runs.sequential.execution import test_move_lifecycle
from tests.integration.agents.runs.sequential.execution.test_move_lifecycle import (
    _lifecycle_harness,
    _move_metadata,
)
from tests.support.substrate.home import sqlite_session, sqlite_storage_provider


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
        self.enterContext(
            patch.object(test_move_lifecycle, "initialize_database", initialize_selected_core)
        )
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
        history = sqlite_session(self.h.connection, self.h.facts._transactions).history.current()
        provider = sqlite_storage_provider(
            Path(temporary.name) / ".branespace", expected_history=history
        )
        self.active_sessions = 0

        @contextmanager
        def tracked_session(*, _phase=False, **values):
            self.active_sessions += 1
            try:
                acquire = provider.phase_session if _phase else provider.session
                with acquire(**values) as session:
                    yield session
            finally:
                self.active_sessions -= 1

        self.storage = RunStorage(
            SimpleNamespace(
                session=tracked_session,
                phase_session=lambda **values: tracked_session(_phase=True, **values),
            ),
            history,
        )
        self.addCleanup(self.storage.close)

        def admit(*, scope, role, callback_ordinal, storage_phase):
            self.storage.require_phase(storage_phase, scope=scope)
            if not self.h.session.current:
                raise RuntimeError("fixture session is not current")
            self.h.session.admissions.append((role, callback_ordinal))
            return self.h.session.revision

        self.h.owner = SequentialAgentMoveLifecycleOwner(
            job=self.h.owner._job,
            run=self.h.owner._run,
            actor_id=self.h.owner._actor_id,
            storage=self.storage,
            session=SimpleNamespace(
                require_callback_admission_in_current_transaction=admit,
                accept_callback_settlement=self.h.session.accept_callback_settlement,
            ),
        )
        self.operation = _Operation()
        acquire = self.operation.acquire

        def dispatch(**values):
            self.assertIsNone(self.storage._phase)
            self.assertEqual(self.active_sessions, 0)
            return acquire(**values)

        self.operation.acquire = dispatch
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
                consume_read=lambda scope, phase, **_: self.ledger(phase).require_active(scope),
                review_disclosure=lambda _: self.fail("No disclosure review after lost delivery"),
            ),
            model=SimpleNamespace(
                _ledger=self.ledger,
                _storage=self.storage,
                _bound=SimpleNamespace(
                    identity=identity, require_current=lambda phase: phase.require()
                ),
            ),
            live=SimpleNamespace(
                read_current_boundary=lambda scope, _, phase: phase.require(scope=scope),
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

    def ledger(self, phase):
        self.storage.require_phase(phase)
        session = phase.session
        return SequentialAgentModelFactLedgerAdapter(
            transactions=session.transactions,
            events=session.events,
            relation_writer=session.brane_commands,
            relation_store=session.relations,
            storage_phase=phase,
        )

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

    def test_missing_terminal_receipt_rolls_back_and_quarantines_without_retry(self):
        get = SequentialAgentModelFactLedgerAdapter.get_relation
        reached = []

        def missing(ledger, relation_id):
            if self.facts.terminal is not None and relation_id == self.facts.relation.id:
                reached.append(relation_id)
                return None
            return get(ledger, relation_id)

        with (patch.object(SequentialAgentModelFactLedgerAdapter, "get_relation", missing),
              self.assertRaises(SequentialMoveOutcomeUnknown)):
            self.invoke()
        self.assertEqual(reached, [self.facts.relation.id])
        self.assertEqual(self.operation.actions, ["read", "quarantine"])
        self.assertFalse(self.facts.settlement_acknowledged)
        self.assertIsNotNone(self.facts.terminal)
        self.assertIsNone(SQLiteEventStore(self.h.connection).get_event(self.facts.terminal.id))
        (move,) = self.h.runtime_store.list_moves_for_run(self.h.run_id)
        self.assertEqual(move.state, MoveState.RUNNING)
        self.assertTrue(self.h.owner.freeze().outcome_unknown)

    def test_terminal_commit_ack_loss_quarantines_committed_acquisition_without_retry(self):
        write = RunStorage.write
        lost = []

        @contextmanager
        def lose_ack(owner, role):
            with write(owner, role) as phase:
                yield phase
            if role == "move.terminal":
                lost.append(role)
                raise TransactionCommitOutcomeUnknownError("terminal acknowledgement lost")

        with (patch.object(RunStorage, "write", lose_ack),
              self.assertRaises(SequentialMoveOutcomeUnknown)):
            self.invoke()
        self.assertEqual(lost, ["move.terminal"])
        self.assertEqual(self.operation.actions, ["read", "quarantine"])
        self.assertFalse(self.facts.settlement_acknowledged)
        self.assertEqual(SQLiteEventStore(self.h.connection).get_event(self.facts.terminal.id), self.facts.terminal)
        (move,) = self.h.runtime_store.list_moves_for_run(self.h.run_id)
        self.assertEqual(move.state, MoveState.COMPLETED)
        self.assertTrue(self.h.owner.freeze().outcome_unknown)
