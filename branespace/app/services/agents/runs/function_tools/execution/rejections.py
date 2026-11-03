"""Acknowledge canonical no-Move rejection metadata before worker publication."""

from __future__ import annotations

from threading import get_ident

from branespace.app.services.agents.tools.execution.model_moves import FunctionToolModelMoves
from branespace.kernel.domain.tools.agent.execution.operations import (
    validate_tool_proposal_rejection_fact,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError


class FunctionToolProposalRejections:
    def __init__(self, *, model_moves):
        if type(model_moves) is not FunctionToolModelMoves:
            raise TypeError("tool_rejection_model_invalid")
        self._model, self._admission = model_moves, model_moves._bound.admission
        self._storage = model_moves._storage
        self._closed = False

    def _require_storage(self, phase):
        self._model._require_storage(phase)
        if self._storage is not self._model._storage:
            raise RuntimeError("tool_rejection_storage_changed")

    def record(self, *, source_model_move_id, proposal_ordinal, binding_digest, diagnostic_code):
        if self._closed or self._model._closed or get_ident() != self._model._thread:
            raise RuntimeError("tool_rejection_journal_closed")
        value = validate_tool_proposal_rejection_fact(
            {
                "schema_version": 1,
                "revision": 1,
                "run_id": self._admission._run_id,
                "source_model_move_id": source_model_move_id,
                "proposal_ordinal": proposal_ordinal,
                "binding_digest": binding_digest,
                "diagnostic_code": diagnostic_code,
            }
        )
        phase = None
        try:
            with self._storage.write("tool_proposal_rejection") as phase:
                self._require_storage(phase)
                scope = phase.scope
                self._model._clock()
                self._admission.require_rejection_record_current(scope=scope, phase=phase)
                prefix = self._model._completed_prefix(phase)
                if not prefix or prefix[-1].id != source_model_move_id:
                    raise RuntimeError("tool_rejection_prefix_changed")
                event = phase.session.tool_rejections.append(
                    scope=scope,
                    payload=value,
                    expected_job_id=self._admission._job_id,
                    expected_binding_digest=self._admission._binding.digest,
                )
                self._require_storage(phase)
        except TransactionOutcomeUnknownError:
            self._closed = True
            raise
        except Exception:
            self._closed = True
            if phase is not None:
                phase.require_rolled_back()
            raise
        try:
            with self._model._snapshot() as phase:
                self._require_storage(phase)
                self._readback(event, phase)
                self._require_storage(phase)
        except Exception:
            self._closed = True
            raise TransactionOutcomeUnknownError("tool_rejection_acknowledgement_unknown") from None
        return event

    def _readback(self, event, phase):
        events = phase.session.tool_rejections.list_for_run(self._admission._run_id)
        if not events or events[-1] != event:
            raise RuntimeError("tool_rejection_readback_changed")

    def close(self):
        self._closed = True
