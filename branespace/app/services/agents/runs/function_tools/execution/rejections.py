"""Acknowledge canonical no-Move rejection metadata before worker publication."""

from __future__ import annotations

from threading import get_ident

from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.app.services.agents.tools.execution.model_moves import FunctionToolModelMoves
from branespace.data_layer.sqlite.agents.delegations.tool_proposal_rejections import (
    SQLiteToolProposalRejectionStore,
)
from branespace.kernel.domain.tools.agent.execution.operations import (
    validate_tool_proposal_rejection_fact,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError


class FunctionToolProposalRejections:
    def __init__(self, *, model_moves):
        if type(model_moves) is not FunctionToolModelMoves:
            raise TypeError("tool_rejection_model_invalid")
        self._model, self._admission = model_moves, model_moves._bound.admission
        self._transactions = model_moves._transactions
        self._store = SQLiteToolProposalRejectionStore(
            self._admission._connection, transactions=self._transactions
        )
        self._closed = False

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
        scope = None
        try:
            with runtime_currentness_transaction(self._transactions) as scope:
                self._model._clock()
                self._admission.require_rejection_record_current(scope=scope)
                prefix = self._model._completed_prefix()
                if not prefix or prefix[-1].id != source_model_move_id:
                    raise RuntimeError("tool_rejection_prefix_changed")
                event = self._store.append(
                    scope=scope,
                    payload=value,
                    expected_job_id=self._admission._job_id,
                    expected_binding_digest=self._admission._binding.digest,
                )
        except TransactionOutcomeUnknownError:
            self._closed = True
            raise
        except Exception:
            self._closed = True
            self._transactions.require_rolled_back(scope)
            raise
        try:
            self._readback(event)
        except Exception:
            self._closed = True
            raise TransactionOutcomeUnknownError("tool_rejection_acknowledgement_unknown") from None
        return event

    def _readback(self, event):
        events = self._store.list_for_run(self._admission._run_id)
        if not events or events[-1] != event:
            raise RuntimeError("tool_rejection_readback_changed")

    def close(self):
        self._closed = True
