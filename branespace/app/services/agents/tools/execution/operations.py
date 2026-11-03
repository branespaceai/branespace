"""Transaction composition for a host-owned, serial tool invocation journal.

The Run coordinator supplies current authority checks. This journal never
selects a provider, acquires credentials, invokes a handler, or grants access.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from threading import get_ident
from typing import Any
from uuid import uuid4

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.services.agents.runs.function_tools.execution.persistence import (
    RunStorage,
    RunStoragePhase,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.authority.run_admission import (
    ToolLeafConsumerRequirement,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    ModelToolsAuthorityScope,
    ToolUseAuthorityScope,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBindingSet
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_MOVE_TYPE,
    TOOL_INVOCATION_RESERVATION_SCHEMA_ID,
    RunToolLimits,
    ToolInvocationReservation,
    tool_invocation_move_metadata,
)
from branespace.kernel.domain.tools.agent.execution.worker_values import ToolObservation
from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_RESULT_BYTES,
    MAX_TOOL_OPERATION_SECONDS,
    require_correlation_id,
    tool_timestamp,
)
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
)
from branespace.kernel.ports.tools.invocation_commands import (
    ToolInvocationDispatchCommand,
    ToolInvocationReserveCommand,
    ToolInvocationSettleCommand,
)
from branespace.kernel.ports.tools.invocations import ToolInvocationRecord
from branespace.kernel.services.extensions.runtime.service import RuntimeService


class ToolInvocationJournalError(RuntimeError):
    """A fixed host-integrity error. No exception text proves an external outcome."""


class ToolSettlementAuthorityUnavailable(ToolInvocationJournalError):
    """The settlement writer rejected authority before applying its command."""


class _InvocationSeal:
    __slots__ = ()

    def __copy__(self):
        raise TypeError("tool_invocation_seal_is_identity_only")

    def __deepcopy__(self, memo):
        raise TypeError("tool_invocation_seal_is_identity_only")

    def __reduce__(self):
        raise TypeError("tool_invocation_seal_is_nonserializable")

    def __repr__(self) -> str:
        return "<private tool invocation seal>"


class FunctionToolInvocationJournal:
    def __init__(
        self,
        *,
        connection: Any = None,
        transactions: ScopedTransactionManager | None = None,
        storage: RunStorage,
        expected_history: CoreHistoryAdmission | None = None,
        bindings: SavedToolBindingSet,
        limits: RunToolLimits,
        run_id: str,
        worker_generation: str,
        requirements: tuple[ToolLeafConsumerRequirement, ...],
        agent_use_scopes: tuple[ToolUseAuthorityScope, ...],
        leaf_scopes: tuple[tuple[str, str], ...],
        model_scope: ModelToolsAuthorityScope,
        require_current: Callable[..., None],
        require_settlement_current: Callable[..., None] | None = None,
        utc_now: Callable[[], datetime] = lambda: datetime.now(UTC).replace(microsecond=0),
        monotonic_now: Callable[[], float] = time.monotonic,
    ):
        if (
            type(bindings) is not SavedToolBindingSet
            or type(limits) is not RunToolLimits
            or not callable(require_current)
            or require_settlement_current is not None
            and not callable(require_settlement_current)
        ):
            raise ToolInvocationJournalError("tool_journal_binding_invalid")
        limits.require_bindings(bindings)
        self._run_id, self._worker_generation = (
            require_correlation_id(run_id),
            require_correlation_id(worker_generation),
        )
        self._bindings, self._limits = bindings, limits
        if type(model_scope) is not ModelToolsAuthorityScope or any(
            len(items) != len(bindings.bindings)
            for items in (requirements, agent_use_scopes, leaf_scopes)
        ):
            raise ToolInvocationJournalError("tool_journal_authority_binding_invalid")
        model_scope.require_binding_set(bindings)
        self._model_scope = model_scope
        self._authority = {}
        for binding, requirement, agent_use, leaf in zip(
            bindings.bindings, requirements, agent_use_scopes, leaf_scopes, strict=True
        ):
            if (
                type(requirement) is not ToolLeafConsumerRequirement
                or type(agent_use) is not ToolUseAuthorityScope
                or type(leaf) is not tuple
                or len(leaf) != 2
                or requirement.payload["run_id"] != self._run_id
                or requirement.payload["worker_generation"] != self._worker_generation
                or requirement.payload["saved_profile_tool_binding_digest"] != binding.digest
            ):
                raise ToolInvocationJournalError("tool_journal_authority_binding_invalid")
            self._authority[binding.digest] = (requirement, agent_use, leaf)
        self._storage, self._history = storage, expected_history
        if (
            connection is not None
            or transactions is not None
            or type(expected_history) is not CoreHistoryAdmission
            or type(storage) is not RunStorage
            or storage.history != expected_history
        ):
            raise ToolInvocationJournalError("tool_journal_storage_invalid")
        self._require_current, self._utc_now = require_current, utc_now
        self._require_settlement_current = (
            require_current if require_settlement_current is None else require_settlement_current
        )
        self._monotonic_now = monotonic_now
        self._last_monotonic = float("-inf")
        self._run_deadline_monotonic = (
            self._monotonic_time()
            + (
                tool_timestamp(limits.payload["deadline"]) - tool_timestamp(self._now())
            ).total_seconds()
        )
        self._seal_deadline_monotonic = None
        self._thread = get_ident()
        self._closed = self._busy = self._consumed = self._stopped = False
        self._seal: _InvocationSeal | None = None
        self._record: ToolInvocationRecord | None = None
        # Acknowledged metadata survives retirement of active effect custody.
        self._records: dict[str, ToolInvocationRecord] = {}
        self._operation_approvals = None
        self._preparation_deadlines = {}

    def _require_storage(self, phase, *, scope=None):
        self._storage.require_phase(phase)
        if self._history != self._storage.history:
            raise ToolInvocationJournalError("tool_journal_storage_changed")
        if scope is not None:
            phase.require(scope=scope)
        return phase.session

    @contextmanager
    def _transaction(self, operation="tool_invocation"):
        # These commands already carry the exact Run's host-owned guard. Admit
        # the native writer once and share it with its repositories; the phase
        # still confirms current storage authority independently before commit.
        selected = operation in {
            "tool_reservation", "tool_dispatch_marker", "tool_settlement",
        } and self._uses_selected_revalidation(settlement=operation == "tool_settlement")
        writer = self._storage._admitted_writer if selected else self._storage.write
        with writer(operation) as phase:
            self._require_storage(phase)
            yield phase
            self._require_storage(phase)

    def _read_record(self, invocation_id, *, phase=None):
        if phase is not None:
            self._require_storage(phase)
            return phase.session.tool_invocations.get(invocation_id)
        with self._storage.read("tool_invocation_readback") as phase:
            self._require_storage(phase)
            return phase.session.tool_invocations.get(invocation_id)

    def _runtime_service(self, phase: RunStoragePhase):
        self._require_storage(phase)
        session = phase.session
        return RuntimeService(
            runtime=session.runtime,
            events=session.events,
            transactions=session.transactions,
        )

    def _check(self) -> None:
        if self._closed or self._busy or get_ident() != self._thread:
            raise ToolInvocationJournalError("tool_journal_unavailable")

    def _now(self) -> str:
        value = self._utc_now()
        if type(value) is not datetime or value.tzinfo is not UTC or value.microsecond:
            raise ToolInvocationJournalError("tool_journal_clock_invalid")
        return value.strftime("%Y-%m-%dT%H:%M:%SZ")

    def _monotonic_time(self) -> float:
        value = self._monotonic_now()
        if (
            type(value) not in (int, float)
            or not math.isfinite(value)
            or value < self._last_monotonic
        ):
            raise ToolInvocationJournalError("tool_journal_clock_invalid")
        self._last_monotonic = value
        return value

    def preparation_deadline(self, approval: ToolOperationApproval) -> int:
        """Check current authority before maintenance, without holding locks over I/O."""
        self._check()
        if (
            self._seal is not None
            or self._stopped
            or type(approval) is not ToolOperationApproval
            or approval.payload["state"] != "approved"
        ):
            raise ToolInvocationJournalError("tool_journal_preparation_unavailable")

        def read():
            with self._transaction("tool_preparation") as phase:
                scope = phase.scope
                if (
                    phase.session.tool_approvals.get_by_id(approval.payload["approval_id"])
                    != approval
                ):
                    raise ToolInvocationJournalError("tool_journal_preparation_unavailable")
                if self._require_current(scope, approval, phase=phase) is not None:
                    raise ToolInvocationJournalError("tool_journal_currentness_invalid")
                now = tool_timestamp(self._now())
                started = self._monotonic_time()
                remaining = self._run_deadline_monotonic - started
                deadline = min(
                    now + timedelta(seconds=min(MAX_TOOL_OPERATION_SECONDS, remaining)),
                    tool_timestamp(approval.payload["deadline"]),
                    tool_timestamp(self._limits.payload["deadline"]),
                )
                if deadline <= now:
                    raise ToolInvocationJournalError("tool_journal_approval_expired")
                retained = self._preparation_deadlines.setdefault(
                    approval.digest,
                    (int(deadline.timestamp() * 1000), started + (deadline - now).total_seconds()),
                )
                if retained[0] <= int(now.timestamp() * 1000) or retained[1] <= started:
                    raise ToolInvocationJournalError("tool_journal_approval_expired")
                return retained[0]

        return self._with_presenter(approval, read)

    def reserve(
        self,
        *,
        approval: ToolOperationApproval,
        arguments: Mapping[str, Any],
        result_limit_bytes: int = MAX_RESULT_BYTES,
        oauth_fences: Mapping[str, Any] | None = None,
    ) -> _InvocationSeal:
        return self._with_presenter(
            approval,
            lambda: self._reserve(
                approval=approval,
                arguments=arguments,
                result_limit_bytes=result_limit_bytes,
                oauth_fences=oauth_fences,
            ),
        )

    def _reserve(self, *, approval, arguments, result_limit_bytes, oauth_fences):
        self._check()
        if self._seal is not None or self._stopped or type(approval) is not ToolOperationApproval:
            raise ToolInvocationJournalError("tool_journal_reservation_unavailable")
        arguments = bounded_json_value(arguments)
        value = approval.payload
        candidates = [
            item
            for item in self._bindings.bindings
            if item.digest == value["saved_profile_tool_binding_digest"]
        ]
        if (
            len(candidates) != 1
            or value["state"] != "approved"
            or value["run_id"] != self._run_id
            or value["worker_generation"] != self._worker_generation
            or value["saved_profile_tool_binding_set_digest"] != self._bindings.digest
            or candidates[0].request_commitment(arguments) != value["canonical_request_digest"]
        ):
            raise ToolInvocationJournalError("tool_journal_request_changed")
        requirement, agent_use, leaf = self._authority[candidates[0].digest]
        approval.require_context(
            bindings=self._bindings,
            requirement=requirement,
            agent_use=agent_use,
            model=self._model_scope,
            leaf_scope_schema_id=leaf[0],
            leaf_scope_digest=leaf[1],
            canonical_request_digest=candidates[0].request_commitment(arguments),
        )
        invocation_id = str(uuid4())
        self._busy = True
        try:
            with self._transaction("tool_reservation") as phase:
                scope = phase.scope
                if self._require_current(scope, approval, phase=phase) is not None:
                    raise ToolInvocationJournalError("tool_journal_currentness_invalid")
                # Lock acquisition and authority reads may outlive an approval.
                now = self._now()
                started_monotonic = self._monotonic_time()
                remaining = int(self._run_deadline_monotonic - started_monotonic)
                deadlines = [
                    tool_timestamp(now)
                    + timedelta(seconds=min(MAX_TOOL_OPERATION_SECONDS, remaining)),
                    tool_timestamp(value["deadline"]),
                    tool_timestamp(self._limits.payload["deadline"]),
                ]
                preparation = self._preparation_deadlines.get(approval.digest)
                if preparation is not None:
                    deadlines.extend(
                        (
                            datetime.fromtimestamp(preparation[0] / 1000, UTC),
                            tool_timestamp(now)
                            + timedelta(seconds=preparation[1] - started_monotonic),
                        )
                    )
                deadline = min(deadlines).strftime("%Y-%m-%dT%H:%M:%SZ")
                if now >= deadline:
                    raise ToolInvocationJournalError("tool_journal_approval_expired")
                operation_fields = {
                    "schema_id": TOOL_INVOCATION_RESERVATION_SCHEMA_ID,
                    "schema_version": 1,
                    "invocation_id": invocation_id,
                    "approved_record": approval.payload,
                    "limits": self._limits.payload,
                    "argument_bytes": len(canonical_json_bytes(arguments)),
                    "result_limit_bytes": result_limit_bytes,
                    "issued_at": now,
                    "deadline": deadline,
                    "nonce": str(uuid4()),
                }
                record = self._reserve_record(phase, operation_fields, approval, oauth_fences)
                seal = _InvocationSeal()
            if self._read_record(invocation_id) != record:
                raise ToolInvocationJournalError("tool_journal_reservation_readback_uncertain")
            self._seal, self._record, self._consumed = seal, record, False
            self._records[invocation_id] = record
            self._seal_deadline_monotonic = (
                started_monotonic + (tool_timestamp(deadline) - tool_timestamp(now)).total_seconds()
            )
            if preparation is not None:
                self._seal_deadline_monotonic = min(self._seal_deadline_monotonic, preparation[1])
            return seal
        except BaseException:
            self.close()
            raise
        finally:
            self._busy = False

    def inspect(self, seal: _InvocationSeal) -> ToolInvocationRecord:
        self._check()
        if seal is not self._seal or self._record is None:
            raise ToolInvocationJournalError("tool_invocation_seal_invalid")
        return self._record

    def caller_for(self, seal: _InvocationSeal) -> str:
        """Attribution comes from the sealed Agent consumer, never the leaf provider."""
        record = self.inspect(seal)
        binding_digest = record.reservation.approval.payload["saved_profile_tool_binding_digest"]
        return self._authority[binding_digest][0].payload["agent_provider_plugin_id"]

    def mark_dispatch_started(
        self, seal: _InvocationSeal, *, protected_resource_dispatch=None
    ) -> ToolInvocationRecord:
        return self._with_presenter(
            self.inspect(seal).reservation.approval,
            lambda: self._mark_dispatch_started(
                seal, protected_resource_dispatch=protected_resource_dispatch
            ),
        )

    def _mark_dispatch_started(self, seal, *, protected_resource_dispatch=None):
        record = self.inspect(seal)
        if self._consumed:
            raise ToolInvocationJournalError("tool_invocation_seal_consumed")
        self._consumed = True
        self._busy = True
        try:
            with self._transaction("tool_dispatch_marker") as phase:
                scope = phase.scope
                if (
                    self._require_current(scope, record.reservation.approval, phase=phase)
                    is not None
                ):
                    raise ToolInvocationJournalError("tool_journal_currentness_invalid")
                if (
                    self._seal_deadline_monotonic is None
                    or self._monotonic_time() >= self._seal_deadline_monotonic
                ):
                    raise ToolInvocationJournalError("tool_journal_deadline_expired")
                dispatched_at = self._now()
                if self._uses_selected_revalidation(settlement=False):
                    command = ToolInvocationDispatchCommand.capture(
                        self._history, record, dispatched_at=dispatched_at,
                        protected_resource_dispatch=protected_resource_dispatch,
                    )
                    dispatched = phase.session.tool_invocations.apply_command(command, scope=scope)
                else:
                    dispatched = phase.session.tool_invocations.mark_dispatch_started(
                        scope=scope, expected=record, dispatched_at=dispatched_at,
                        protected_resource_dispatch=protected_resource_dispatch,
                    )
            if self._read_record(record.reservation.payload["invocation_id"]) != dispatched:
                raise ToolInvocationJournalError("tool_journal_dispatch_readback_uncertain")
            self._record = dispatched
            self._records[record.reservation.payload["invocation_id"]] = dispatched
            return dispatched
        finally:
            self._busy = False

    def operation_deadline_ns(self, seal: _InvocationSeal) -> int:
        """Conservatively anchor the remaining journal budget to the shared host clock."""
        anchor = time.monotonic_ns()
        record = self.inspect(seal)
        if self._seal_deadline_monotonic is None:
            raise ToolInvocationJournalError("tool_journal_deadline_expired")
        remaining = min(
            self._seal_deadline_monotonic - self._monotonic_time(),
            (
                tool_timestamp(record.reservation.payload["deadline"]) - tool_timestamp(self._now())
            ).total_seconds(),
            MAX_TOOL_OPERATION_SECONDS,
        )
        if remaining <= 0:
            raise ToolInvocationJournalError("tool_journal_deadline_expired")
        return anchor + int(remaining * 1_000_000_000)

    def revalidate(self, seal: _InvocationSeal) -> None:
        """Read current authority and the exact canonical prefix without dispatch."""
        return self._with_presenter(
            self.inspect(seal).reservation.approval, lambda: self._revalidate(seal)
        )

    def revalidate_settlement(self, seal: _InvocationSeal) -> None:
        """A distinct readback gate for an already acknowledged dispatch marker."""
        expected = self.inspect(seal)
        if expected.dispatch is None:
            raise ToolInvocationJournalError("tool_settlement_dispatch_required")
        if expected.reservation.approval.remote:
            return self._revalidate(seal, settlement=True)
        return self._with_presenter(
            expected.reservation.approval, lambda: self._revalidate(seal, settlement=True)
        )

    def _revalidate(self, seal, *, settlement=False):
        expected = self.inspect(seal)
        self._busy = True
        try:
            boundary = (
                self._storage._tool_revalidation_readback()
                if self._uses_selected_revalidation(settlement=settlement)
                else self._transaction("tool_revalidation")
            )
            with boundary as phase:
                scope = phase.scope
                require = self._require_settlement_current if settlement else self._require_current
                if require(scope, expected.reservation.approval, phase=phase) is not None:
                    raise ToolInvocationJournalError("tool_journal_currentness_invalid")
                if (
                    self._read_record(expected.reservation.payload["invocation_id"], phase=phase)
                    != expected
                ):
                    raise ToolInvocationJournalError("tool_journal_prefix_changed")
        finally:
            self._busy = False

    def require_not_dispatched(self, seal: _InvocationSeal) -> ToolInvocationRecord:
        """Prove absence from the ledger, never from a stale process-local record.

        A dispatch-marker commit may have succeeded before its acknowledgement
        was lost. That case cannot become a fabricated no-effect settlement.
        """
        expected = self.inspect(seal)
        current = self._read_record(expected.reservation.payload["invocation_id"])
        if current != expected or current.dispatch is not None:
            raise ToolInvocationJournalError("tool_dispatch_absence_unproven")
        return current

    def settle(
        self,
        seal: _InvocationSeal,
        *,
        observation: ToolObservation,
        response_admission_digest: str | None = None,
        result_bytes: int = 0,
    ) -> ToolInvocationRecord:
        def operation():
            return self._settle(
                seal,
                observation=observation,
                response_admission_digest=response_admission_digest,
                result_bytes=result_bytes,
            )

        if (
            observation.payload["effect_certainty"] == "no_effect"
            or self.inspect(seal).reservation.approval.remote
        ):
            # Route revocation withdraws future effects, not the responsibility
            # to record the result of a tool request already dispatched.
            return operation()
        return self._with_presenter(self.inspect(seal).reservation.approval, operation)

    def _settle(self, seal, *, observation, response_admission_digest, result_bytes):
        record = self.inspect(seal)
        self._busy = True
        try:
            with self._transaction("tool_settlement") as phase:
                scope = phase.scope
                if (
                    observation.payload["settlement"] == "succeeded"
                    or observation.payload["effect_certainty"] != "no_effect"
                ):
                    try:
                        if self._require_settlement_current(
                            scope, record.reservation.approval, phase=phase
                        ) is not None:
                            raise ToolInvocationJournalError("tool_journal_currentness_invalid")
                    except Exception:
                        raise ToolSettlementAuthorityUnavailable(
                            "tool_settlement_authority_unavailable"
                        ) from None
                if self._uses_selected_revalidation(settlement=True):
                    command = ToolInvocationSettleCommand.capture(
                        self._history, record, observation=observation,
                        response_admission_digest=response_admission_digest,
                        result_bytes=result_bytes, settled_at=self._now(),
                    )
                    settled = phase.session.tool_invocations.apply_command(command, scope=scope)
                else:
                    self._runtime_service(phase).transition_move_in_current_transaction(
                        scope=scope, move_id=record.reservation.payload["move_id"],
                        state=MoveState.COMPLETED, actor_id=record.reservation.approval.actor_id,
                    )
                    settled = phase.session.tool_invocations.record_settlement(
                        scope=scope, expected=record, observation=observation,
                        response_admission_digest=response_admission_digest,
                        result_bytes=result_bytes, settled_at=self._now(),
                    )
            if self._read_record(record.reservation.payload["invocation_id"]) != settled:
                raise ToolInvocationJournalError("tool_journal_settlement_readback_uncertain")
            self._stopped = settled.settlement["recovery"] == "stop"
            self._records[record.reservation.payload["invocation_id"]] = settled
            self._record = self._seal = None
            return settled
        except BaseException:
            self.close()
            raise
        finally:
            self._busy = False

    def _with_presenter(self, approval, operation):
        self._check()
        if self._operation_approvals is None:
            return operation()
        # Currentness owns this lane before the writer and may read a presenter.
        # Waiting for it under presenter custody would invert that lock order.
        with plugin_runtime_callback_gate():
            return self._operation_approvals._guard_admission(approval, operation)

    def close(self) -> None:
        if get_ident() != self._thread:
            raise ToolInvocationJournalError("tool_journal_unavailable")
        self._closed = True
        self._record = self._seal = None
        self._seal_deadline_monotonic = None

    def __repr__(self) -> str:
        return "<private function tool invocation journal>"

    def __reduce__(self):
        raise TypeError("tool_invocation_journal_is_nonserializable")

    def __copy__(self):
        raise TypeError("tool_invocation_journal_is_identity_only")

    def __deepcopy__(self, memo):
        raise TypeError("tool_invocation_journal_is_identity_only")

    def _reserve_record(self, phase, operation_fields, approval, oauth_fences):
        if self._uses_selected_revalidation(settlement=False):
            command = ToolInvocationReserveCommand.capture(
                self._history, operation_fields, expected_oauth_fences=oauth_fences,
            )
            return phase.session.tool_invocations.apply_command(command, scope=phase.scope)
        # Replacement/custom guards retain the original generic transaction.
        scope = phase.scope
        approval.transition("consumed", expected_revision=2, now=operation_fields["issued_at"])
        move = self._runtime_service(phase).create_move_in_current_transaction(
            scope=scope, run_id=self._run_id, move_type=TOOL_INVOCATION_MOVE_TYPE,
            payload=tool_invocation_move_metadata(
                invocation_id=operation_fields["invocation_id"], approval=approval,
            ), actor_id=approval.actor_id,
        )
        self._runtime_service(phase).transition_move_in_current_transaction(
            scope=scope, move_id=move.id, state=MoveState.RUNNING, actor_id=approval.actor_id,
        )
        operation_fields = operation_fields | {"move_id": move.id}
        if approval.payload["authentication_class"] == "oauth_bearer":
            derived = phase.session.tool_invocations.prepare_oauth_fences(
                scope=scope, operation_fields=operation_fields,
            )
            if oauth_fences is not None and oauth_fences != derived:
                raise ToolInvocationJournalError("tool_oauth_fence_invalid")
            oauth_fences = derived
        reservation = ToolInvocationReservation(operation_fields | {
            "oauth_fences": oauth_fences if oauth_fences is not None else dict.fromkeys((
                "credential_revision", "access_token_release_seal_digest", "credential_use_fence_digest",
            )),
        })
        return phase.session.tool_invocations.create_reserved(scope=scope, reservation=reservation)

    def _uses_selected_revalidation(self, *, settlement):
        """Choose exact original callbacks before acquiring any native owner."""
        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            _REVALIDATION_IMPLEMENTATIONS as currentness_methods,
        )
        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            FunctionToolRunCurrentness,
        )
        from branespace.app.services.agents.tools.authority.admission import (
            _REVALIDATION_IMPLEMENTATIONS as admission_methods,
        )
        from branespace.app.services.agents.tools.authority.admission import (
            FunctionToolRunAdmission,
        )

        require = self._require_settlement_current if settlement else self._require_current
        admission = getattr(require, "__self__", None)
        index = int(settlement)
        if (
            type(admission) is not FunctionToolRunAdmission
            or getattr(require, "__func__", None) is not admission_methods[index][1]
            or any(getattr(getattr(admission, name), "__func__", None) is not original
                   for name, original in admission_methods)
        ):
            return False
        boundary = (
            admission._read_settlement_boundary if settlement else admission._read_current_boundary
        )
        live = getattr(boundary, "__self__", None)
        return (
            type(live) is FunctionToolRunCurrentness
            and getattr(boundary, "__func__", None) is currentness_methods[index][1]
            and all(getattr(getattr(live, name), "__func__", None) is original
                    for name, original in currentness_methods)
            and admission._storage is self._storage and live._storage is self._storage
            and admission._history == self._history == self._storage.history
            and admission._run_id == self._run_id == live._run.id
            and admission._worker_generation == self._worker_generation
            and admission._binding is live._binding
            and admission._execution_facts == live._execution_facts
        )
