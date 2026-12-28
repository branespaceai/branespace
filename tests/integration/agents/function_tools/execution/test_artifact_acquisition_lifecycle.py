"""Retained optional-profile snapshot reads settle independently of file publication."""

from __future__ import annotations

import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.execution.coordinator.model import (
    _model_fact_ledger,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveEffect,
    SequentialMoveIntentEvidence,
    SequentialMoveLifecycleUnavailable,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRole,
    SequentialMoveTerminalEvidence,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.acquisition_integrity import (
    require_acquisition_fact_inventory,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.fact_integrity import (
    SequentialMoveFactEvidence,
    require_sequential_inspection_move_facts,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    _require_known_terminal_snapshot,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.tools.agent.authority.scopes import (
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition_facts import (
    ACQUISITION_EVENT_SOURCE,
    ACQUISITION_INTENT_EVENT_TYPE,
    ACQUISITION_INTENT_SCHEMA_ID,
    ACQUISITION_MOVE_METADATA_SCHEMA_ID,
    ACQUISITION_RELATION_TYPE,
    ACQUISITION_TERMINAL_EVENT_TYPE,
    ACQUISITION_TERMINAL_SCHEMA_ID,
    ComputerArtifactAcquisitionIntent,
    ComputerArtifactAcquisitionTerminal,
    acquisition_relation_participants,
)
from tests.integration.agents.runs.sequential.execution.test_move_lifecycle import (
    _lifecycle_harness,
    _move_metadata,
)

_ROLE = SequentialMoveRole.COMPUTER_ARTIFACT_ACQUISITION


def _metadata(profile=OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE):
    result = _move_metadata(_ROLE)
    result.pop("allowance_ordinal")
    return result | {
        "schema_id": ACQUISITION_MOVE_METADATA_SCHEMA_ID,
        "execution_profile": profile,
    }


@contextmanager
def _acquisition_harness(profile=OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE):
    with (
        tempfile.TemporaryDirectory() as directory,
        _lifecycle_harness(Path(directory), execution_profile=profile) as harness,
    ):
        yield harness


class _Facts:
    def __init__(self, harness):
        self.harness = harness
        self.events = SQLiteEventStore(harness.connection)
        self.relations = SQLiteRelationStore(harness.connection)
        self.intent = self.terminal = self.relation = None
        self.fail_readback = False

    def invoke(self, execute_effect, *, profile=OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE):
        return self.harness.owner.invoke_computer_artifact_acquisition(
            move_metadata=_metadata(profile), facts=self, execute_effect=execute_effect
        )

    def append_computer_artifact_acquisition_intent_in_current_transaction(
        self, *, scope, move, callback_ordinal, storage_phase
    ):
        self.harness.owner._storage.require_phase(storage_phase, scope=scope)
        self.intent = _model_fact_ledger(storage_phase).append(
            event_type=ACQUISITION_INTENT_EVENT_TYPE,
            source=ACQUISITION_EVENT_SOURCE,
            actor_id=move.payload["agent_provider_plugin_id"],
            payload=ComputerArtifactAcquisitionIntent(
                dict(move.payload)
                | {
                    "schema_id": ACQUISITION_INTENT_SCHEMA_ID,
                    "job_id": self.harness.owner._job.id,
                    "run_id": move.run_id,
                    "move_id": move.id,
                    "operation_id": str(uuid4()),
                    "source_binding_digest": move.payload["role_binding_digest"],
                    "request_commitment": "sha256:" + "b" * 64,
                    "read_approval_id": str(uuid4()),
                    "acquisition_provider_id": "ai.example.computer.acquire",
                    "acquisition_provider_plugin_id": move.payload["computer_provider_plugin_id"],
                    "acquisition_contract_id": "computer.artifact.acquire.v1",
                    "acquisition_contract_digest": "sha256:" + "c" * 64,
                    "requested_max_bytes": 1024,
                }
            ).payload,
        )
        return SequentialMoveIntentEvidence(role=_ROLE, intent_event_id=self.intent.id)

    def require_computer_artifact_acquisition_intent_readback(
        self, *, move, evidence, storage_phase
    ):
        assert storage_phase.session.events.get_event(evidence.intent_event_id) == self.intent

    def append_computer_artifact_acquisition_terminal_in_current_transaction(
        self, *, scope, move, intent, effect, storage_phase
    ):
        self.harness.owner._storage.require_phase(storage_phase, scope=scope)
        fields = (
            "invocation_id",
            "job_id",
            "run_id",
            "move_id",
            "operation_id",
            "execution_profile",
            "binding_digest",
            "source_binding_digest",
            "request_commitment",
            "read_approval_id",
            "payload_persisted",
            "response_data_persisted",
        )
        self.terminal = _model_fact_ledger(storage_phase).append(
            event_type=ACQUISITION_TERMINAL_EVENT_TYPE,
            source=ACQUISITION_EVENT_SOURCE,
            actor_id=move.payload["agent_provider_plugin_id"],
            payload=ComputerArtifactAcquisitionTerminal(
                {
                    **{key: self.intent.payload[key] for key in fields},
                    "schema_id": ACQUISITION_TERMINAL_SCHEMA_ID,
                    "schema_version": 1,
                    "intent_event_id": intent.intent_event_id,
                    "state": effect.value,
                    "content_commitment": "sha256:" + "d" * 64
                    if effect.value == "acquired"
                    else None,
                    "content_size_bytes": 6 if effect.value == "acquired" else None,
                }
            ).payload,
        )
        self.relation = storage_phase.session.brane_commands.create_relation_in_current_transaction(
            scope=scope,
            relation_type=ACQUISITION_RELATION_TYPE,
            participants=acquisition_relation_participants(
                move_id=move.id,
                intent_event_id=intent.intent_event_id,
                terminal_event_id=self.terminal.id,
            ),
            actor_id=move.payload["agent_provider_plugin_id"],
        )
        return SequentialMoveTerminalEvidence(
            role=_ROLE,
            terminal_event_ids=(self.terminal.id,),
            relation_id=self.relation.id,
        )

    def require_computer_artifact_acquisition_terminal_readback(self, *, storage_phase, **_kwargs):
        if self.fail_readback:
            raise RuntimeError("lost receipt readback")
        assert storage_phase.session.events.get_event(self.terminal.id) == self.terminal
        assert storage_phase.session.relations.get_relation(self.relation.id) == self.relation

    def acknowledge_terminal_commit(self, **_kwargs):
        assert self.harness.owner._storage._phase is None

    def evidence(self, move):
        return SequentialMoveFactEvidence(
            move=move,
            selection_event_id=None,
            intent_event_id=self.intent.id,
            started_event_id=None,
            terminal_event_id=None if self.terminal is None else self.terminal.id,
            trace_event_id=None,
            relation_id=None if self.relation is None else self.relation.id,
        )

    def validate(self, move, *, events=None, evidence=None):
        value = move.payload
        metadata = dict(value) | {
            "binding": {
                "computer_binding": {
                    "provider_id": value["computer_provider_id"],
                    "provider_plugin_id": value["computer_provider_plugin_id"],
                    "resource_reference": value["resource_reference"],
                }
            }
        }
        delegation = SimpleNamespace(
            delegation_id=value["delegation_id"],
            delegation_scope_digest=value["delegation_scope_digest"],
            scope=SimpleNamespace(job_id=self.harness.owner._job.id),
        )
        require_sequential_inspection_move_facts(
            evidence=evidence or self.evidence(move),
            events=events
            or tuple(item for item in (self.intent, self.terminal) if item is not None),
            relations=self.relations,
            metadata=metadata,
            delegation=delegation,
            prior_recall_move=None,
            prior_computer_move_count=0,
        )


class ArtifactAcquisitionLifecycleTests(unittest.TestCase):
    def test_acquired_and_known_unavailable_settle_without_execution_allowance(self):
        with _acquisition_harness() as harness:
            for state in ("acquired", "unavailable"):
                facts = _Facts(harness)
                result = facts.invoke(
                    lambda state=state, **_: SequentialMoveEffect(MoveState.COMPLETED, state)
                )
                self.assertEqual(result.value, state)
                self.assertEqual(result.move.payload["delegation_revision_at_admission"], 1)
                self.assertNotIn("allowance_ordinal", result.move.payload)
                facts.validate(result.move)
                require_acquisition_fact_inventory(
                    (facts.intent, facts.terminal),
                    evidence=(facts.evidence(result.move),),
                    invocation_id=result.move.payload["invocation_id"],
                )
            self.assertEqual(harness.session.revision, 1)
            _require_known_terminal_snapshot(harness.owner.freeze(), cancellation=False)

    def test_uncertain_read_remains_running_and_cannot_be_repeated(self):
        with _acquisition_harness() as harness:
            calls = []
            facts = _Facts(harness)

            def read(**_):
                calls.append("read")
                raise RuntimeError("reply lost")

            with self.assertRaises(SequentialMoveOutcomeUnknown):
                facts.invoke(read)
            (move,) = harness.runtime_store.list_moves_for_run(harness.run_id)
            self.assertEqual(move.state, MoveState.RUNNING)
            facts.validate(move)
            with self.assertRaises(SequentialMoveLifecycleUnavailable):
                facts.invoke(read)
            self.assertEqual(calls, ["read"])
            self.assertTrue(harness.owner.freeze().outcome_unknown)

    def test_invalid_terminal_receipt_rolls_back_without_replaying_external_read(self):
        with _acquisition_harness() as harness:
            facts = _Facts(harness)
            facts.fail_readback = True
            with self.assertRaises(SequentialMoveOutcomeUnknown):
                facts.invoke(lambda **_: SequentialMoveEffect(MoveState.COMPLETED, "acquired"))
            (move,) = harness.runtime_store.list_moves_for_run(harness.run_id)
            self.assertEqual(move.state, MoveState.RUNNING)
            self.assertIsNone(facts.events.get_event(facts.terminal.id))
            self.assertIsNone(facts.relations.get_relation(facts.relation.id))
            self.assertTrue(harness.owner.freeze().outcome_unknown)


class ArtifactAcquisitionMetadataTests(unittest.TestCase):
    pass


class ArtifactAcquisitionModelPrefixTests(unittest.TestCase):
    pass
