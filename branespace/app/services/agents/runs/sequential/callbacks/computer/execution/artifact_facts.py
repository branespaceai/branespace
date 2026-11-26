"""Canonical, content-free evidence for one exact snapshot operation."""

from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveIntentEvidence,
    SequentialMoveOutcomeUnknown,
    SequentialMoveRole,
    SequentialMoveTerminalEvidence,
)
from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    ComputerArtifactAcquisitionResponse,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition_facts import (
    ACQUISITION_EVENT_SOURCE,
    ACQUISITION_INTENT_EVENT_TYPE,
    ACQUISITION_INTENT_SCHEMA_ID,
    ACQUISITION_RELATION_TYPE,
    ACQUISITION_TERMINAL_EVENT_TYPE,
    ACQUISITION_TERMINAL_SCHEMA_ID,
    ComputerArtifactAcquisitionIntent,
    ComputerArtifactAcquisitionTerminal,
    acquisition_relation_participants,
)

_ROLE = SequentialMoveRole.COMPUTER_ARTIFACT_ACQUISITION


class ComputerArtifactFacts:
    def __init__(
        self,
        *,
        storage,
        ledger_for_phase,
        metadata,
        identity,
        source,
        operation_id,
        request_commitment,
        approval_id,
        maximum_bytes,
        admit_read,
    ):
        self._storage, self._ledger_for_phase = storage, ledger_for_phase
        self.metadata, self.identity = metadata, identity
        self.source, self.operation_id = source, operation_id
        self.request_commitment, self.approval_id = request_commitment, approval_id
        self.maximum_bytes = maximum_bytes
        self._admit_read = admit_read
        self.intent = self.terminal = self.relation = self.move = self.response = None
        self._settlement_acknowledged = False

    def _ledger(self, phase):
        self._storage.require_phase(phase)
        return self._ledger_for_phase(phase)

    @property
    def settlement_acknowledged(self):
        """T2 committed and its exact receipt read back; this grants no delivery."""
        return self._settlement_acknowledged

    def _intent_payload(self, move):
        source = self.source.projection
        return ComputerArtifactAcquisitionIntent(
            dict(self.metadata.payload)
            | {
                "schema_id": ACQUISITION_INTENT_SCHEMA_ID,
                "job_id": self.identity.job_id,
                "run_id": self.identity.run_id,
                "move_id": move.id,
                "operation_id": self.operation_id,
                "source_binding_digest": self.source.binding_digest,
                "request_commitment": self.request_commitment,
                "read_approval_id": self.approval_id,
                "acquisition_provider_id": source["acquisition_provider_id"],
                "acquisition_provider_plugin_id": source["acquisition_provider_plugin_id"],
                "acquisition_contract_id": source["contract_id"],
                "acquisition_contract_digest": source["contract_digest"],
                "requested_max_bytes": self.maximum_bytes,
            }
        ).payload

    def append_computer_artifact_acquisition_intent_in_current_transaction(
        self, *, scope, move, callback_ordinal, storage_phase
    ):
        self._ledger(storage_phase).require_active(scope)
        if self.intent is not None or move.sequence != callback_ordinal:
            raise ValueError("computer_artifact_intent_invalid")
        self._admit_read(scope, phase=storage_phase)
        self.intent = self._ledger(storage_phase).append(
            event_type=ACQUISITION_INTENT_EVENT_TYPE,
            actor_id=self.identity.agent_provider_plugin_id,
            source=ACQUISITION_EVENT_SOURCE,
            payload=self._intent_payload(move),
        )
        return SequentialMoveIntentEvidence(role=_ROLE, intent_event_id=self.intent.id)

    def require_computer_artifact_acquisition_intent_readback(
        self, *, move, evidence, storage_phase
    ):
        if (
            self.intent is None
            or evidence.role is not _ROLE
            or evidence.intent_event_id != self.intent.id
            or evidence.supporting_event_ids
            or self.intent.payload != self._intent_payload(move)
            or self._ledger(storage_phase).get_event(self.intent.id) != self.intent
            or self._matching(ACQUISITION_INTENT_EVENT_TYPE, move.id, storage_phase)
            != (self.intent,)
        ):
            raise SequentialMoveOutcomeUnknown("computer_artifact_intent_unknown")

    def append_computer_artifact_acquisition_terminal_in_current_transaction(
        self, *, scope, move, intent, effect, storage_phase
    ):
        self._ledger(storage_phase).require_active(scope)
        if (
            type(effect.value) is not ComputerArtifactAcquisitionResponse
            or effect.terminal_state is not MoveState.COMPLETED
            or self.intent is None
            or intent.intent_event_id != self.intent.id
            or self.terminal is not None
        ):
            raise ValueError("computer_artifact_terminal_invalid")
        self.response = effect.value
        self.terminal = self._ledger(storage_phase).append(
            event_type=ACQUISITION_TERMINAL_EVENT_TYPE,
            actor_id=self.identity.agent_provider_plugin_id,
            source=ACQUISITION_EVENT_SOURCE,
            payload=self._terminal_payload(move, self.response),
        )
        self.relation = self._ledger(storage_phase).create_relation_in_current_transaction(
            scope=scope,
            relation_type=ACQUISITION_RELATION_TYPE,
            participants=acquisition_relation_participants(
                move_id=move.id,
                intent_event_id=self.intent.id,
                terminal_event_id=self.terminal.id,
            ),
            actor_id=self.identity.agent_provider_plugin_id,
        )
        return SequentialMoveTerminalEvidence(
            role=_ROLE, terminal_event_ids=(self.terminal.id,), relation_id=self.relation.id
        )

    def _terminal_payload(self, move, response):
        draft = response.payload.get("artifact")
        return ComputerArtifactAcquisitionTerminal(
            {
                "schema_id": ACQUISITION_TERMINAL_SCHEMA_ID,
                "schema_version": 1,
                "invocation_id": self.identity.invocation_id,
                "job_id": self.identity.job_id,
                "run_id": self.identity.run_id,
                "move_id": move.id,
                "operation_id": self.operation_id,
                "intent_event_id": self.intent.id,
                "execution_profile": self.identity.execution_profile,
                "binding_digest": self.identity.binding_digest,
                "source_binding_digest": self.source.binding_digest,
                "request_commitment": self.request_commitment,
                "read_approval_id": self.approval_id,
                "state": response.outcome,
                "content_commitment": None if draft is None else draft["sha256"],
                "content_size_bytes": None if draft is None else draft["size_bytes"],
                "payload_persisted": False,
                "response_data_persisted": False,
            }
        ).payload

    def require_computer_artifact_acquisition_terminal_readback(
        self, *, move, intent, effect, terminal, storage_phase
    ):
        if (
            move.state is not MoveState.COMPLETED
            or self.terminal is None
            or self.relation is None
            or intent.intent_event_id != self.intent.id
            or terminal.role is not _ROLE
            or terminal.terminal_event_ids != (self.terminal.id,)
            or terminal.relation_id != self.relation.id
            or self.terminal.payload != self._terminal_payload(move, effect.value)
            or self._ledger(storage_phase).get_event(self.terminal.id) != self.terminal
            or self._ledger(storage_phase).get_relation(self.relation.id) != self.relation
            or self._matching(ACQUISITION_TERMINAL_EVENT_TYPE, move.id, storage_phase)
            != (self.terminal,)
        ):
            raise SequentialMoveOutcomeUnknown("computer_artifact_terminal_unknown")

    def acknowledge_terminal_commit(self, *, move, intent, terminal):
        """Keep provisional receipt validation separate from committed custody."""
        if (
            self.terminal is None
            or self.relation is None
            or terminal.terminal_event_ids != (self.terminal.id,)
            or terminal.relation_id != self.relation.id
            or intent.intent_event_id != self.intent.id
        ):
            raise SequentialMoveOutcomeUnknown("computer_artifact_terminal_unknown")
        self.move = move
        self._settlement_acknowledged = True

    def require_acquired(
        self,
        scope,
        operation_id,
        source_binding_digest,
        content_object_id,
        size_bytes,
        *,
        storage_phase,
    ):
        self._ledger(storage_phase).require_active(scope)
        if (
            not self._settlement_acknowledged
            or self.move is None
            or self.move.state is not MoveState.COMPLETED
            or self.response is None
            or self.response.outcome != "acquired"
            or self.response.payload["artifact"]["sha256"] != "sha256:" + content_object_id
            or self.response.payload["artifact"]["size_bytes"] != size_bytes
            or operation_id != self.operation_id
            or source_binding_digest != self.source.binding_digest
            or self._ledger(storage_phase).get_event(self.intent.id) != self.intent
            or self._ledger(storage_phase).get_event(self.terminal.id) != self.terminal
            or self._ledger(storage_phase).get_relation(self.relation.id) != self.relation
        ):
            raise SequentialMoveOutcomeUnknown("computer_artifact_receipt_unavailable")

    def _matching(self, event_type, move_id, storage_phase):
        return tuple(
            event
            for event in self._ledger(storage_phase).list_events_by_type(
                event_types=(event_type,), move_id=move_id
            )
            if event.payload.get("move_id") == move_id
        )
