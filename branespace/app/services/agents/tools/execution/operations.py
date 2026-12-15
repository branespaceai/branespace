"""Transaction composition for a host-owned, serial tool invocation journal.

The Run coordinator supplies current authority checks. This journal never
selects a provider, acquires credentials, invokes a handler, or grants access.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from functools import partial
from threading import get_ident
from typing import Any
from uuid import uuid4

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.services.agents.runs.function_tools.execution.persistence import (
    RunStorage,
    ToolDispatchStorageBusy,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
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
    TOOL_INVOCATION_RESERVATION_SCHEMA_ID,
    RunToolLimits,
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
        self._dispatch_refusal = None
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
    def _transaction(self, operation="tool_invocation", *, tool_inputs=None):
        # These commands already carry the exact Run's host-owned guard. Admit
        # the native writer once and share it with its repositories; the phase
        # still confirms current storage authority independently before commit.
        boundary = (
            self._storage.write(operation)
            if tool_inputs is None
            else self._storage.write(operation, tool_inputs=tool_inputs)
        )
        with boundary as phase:
            self._require_storage(phase)
            yield phase
            self._require_storage(phase)

    def _read_record(self, invocation_id, *, phase=None):
        if phase is not None:
            self._require_storage(phase)
            return phase.session.tool_invocations.get(invocation_id)
        record = self._committed_receipt(invocation_id, approval=False)
        if record is not NotImplemented:
            return record
        with self._storage.read("tool_invocation_readback") as phase:
            self._require_storage(phase)
            return phase.session.tool_invocations.get(invocation_id)

    def _committed_receipt(self, identity, *, approval):
        require_storage = self._require_storage
        if (
            getattr(require_storage, "__func__", None) is not _REQUIRE_STORAGE
            or getattr(require_storage, "__self__", None) is not self
        ):
            return NotImplemented
        if self._history != self._storage.history:
            raise ToolInvocationJournalError("tool_journal_storage_changed")
        return self._storage.committed_tool_receipt(identity, approval=approval)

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
                return self._retain_preparation_deadline(approval, now, started)

        return self._with_presenter(approval, read)

    def _remaining_approval_seconds(self, started):
        # A writer wait or a slow wall clock cannot extend the presenter's approval.
        deadline = self._run_deadline_monotonic
        if self._operation_approvals is not None:
            deadline = min(deadline, self._operation_approvals._approved.deadline_monotonic)
        return deadline - started

    def _retain_preparation_deadline(self, approval, now, started):
        remaining = self._remaining_approval_seconds(started)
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

    def _reserve(
        self, *, approval, arguments, result_limit_bytes, oauth_fences, _credential_read=None
    ):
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
            with self._selected_writer("tool_reservation", approval) as phase:
                scope = phase.scope
                if (
                    _credential_read is not None
                    and phase.session.tool_approvals.get_by_id(approval.payload["approval_id"])
                    != approval
                ):
                    raise ToolInvocationJournalError("tool_journal_preparation_unavailable")
                if (
                    self._require_current(
                        scope,
                        approval,
                        phase=phase,
                        **(
                            {}
                            if _credential_read is None
                            else {"_provider_binding": _credential_read}
                        ),
                    )
                    is not None
                ):
                    raise ToolInvocationJournalError("tool_journal_currentness_invalid")
                # Lock acquisition and authority reads may outlive an approval.
                if _credential_read is not None:
                    cutoff = self._retain_preparation_deadline(
                        approval, tool_timestamp(self._now()), self._monotonic_time()
                    )
                    if not _credential_read.ready(phase, cutoff):
                        # No Move, approval consumption or reservation precedes renewal.
                        return None
                now = self._now()
                started_monotonic = self._monotonic_time()
                remaining = int(self._remaining_approval_seconds(started_monotonic))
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
                record = self._reserve_record(phase, operation_fields, oauth_fences)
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

    def dispatch_storage_refused(self, seal, error) -> bool:
        return (
            type(error) is ToolDispatchStorageBusy
            and seal is self._seal
            and error is self._dispatch_refusal
        )

    def mark_dispatch_started(
        self,
        seal: _InvocationSeal,
        *,
        protected_resource_dispatch=None,
        retry_storage_admission=False,
    ) -> ToolInvocationRecord:
        approval = self.inspect(seal).reservation.approval

        def mark(previous=None):
            return self._with_presenter(
                approval,
                partial(self._mark_dispatch_started, seal, protected_resource_dispatch, previous),
            )

        try:
            return mark()
        except ToolDispatchStorageBusy as refusal:
            if not retry_storage_admission or not self.dispatch_storage_refused(seal, refusal):
                raise
            # The first presenter and writer have exited. Recheck the original
            # deadline and reacquire both under the same approved reservation.
            if self._remaining_operation_seconds(seal) <= 0:
                raise
            return mark(refusal)

    def _mark_dispatch_started(self, seal, protected_resource_dispatch, previous):
        record = self.inspect(seal)
        if self._consumed and not self.dispatch_storage_refused(seal, previous):
            raise ToolInvocationJournalError("tool_invocation_seal_consumed")
        self._dispatch_refusal = None
        self._consumed = True
        self._busy = True
        try:
            with ExitStack() as writer:
                try:
                    phase = writer.enter_context(
                        self._selected_writer("tool_dispatch_marker", record.reservation.approval)
                    )
                except ToolDispatchStorageBusy as error:
                    self._dispatch_refusal = error
                    raise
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
                command = ToolInvocationDispatchCommand.capture(
                    self._history,
                    record,
                    dispatched_at=dispatched_at,
                    protected_resource_dispatch=protected_resource_dispatch,
                )
                dispatched = phase.session.tool_invocations.apply_command(command, scope=scope)
            if self._read_record(record.reservation.payload["invocation_id"]) != dispatched:
                raise ToolInvocationJournalError("tool_journal_dispatch_readback_uncertain")
            self._record = dispatched
            self._records[record.reservation.payload["invocation_id"]] = dispatched
            return dispatched
        finally:
            self._busy = False

    def _remaining_operation_seconds(self, seal: _InvocationSeal) -> float:
        record = self.inspect(seal)
        if self._seal_deadline_monotonic is None:
            raise ToolInvocationJournalError("tool_journal_deadline_expired")
        return min(
            self._seal_deadline_monotonic - self._monotonic_time(),
            (
                tool_timestamp(record.reservation.payload["deadline"]) - tool_timestamp(self._now())
            ).total_seconds(),
            MAX_TOOL_OPERATION_SECONDS,
        )

    def operation_deadline_ns(self, seal: _InvocationSeal) -> int:
        """Conservatively anchor the remaining journal budget to the shared host clock."""
        anchor = time.monotonic_ns()
        remaining = self._remaining_operation_seconds(seal)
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

    def revalidate_bearer(self, seal: _InvocationSeal, *, settlement=False) -> None:
        """Fresh authority, canonical prefix and credential fence in one owned read."""
        expected = self.inspect(seal)
        if expected.dispatch is None or expected.settlement is not None:
            raise ToolInvocationJournalError("tool_bearer_dispatch_required")
        if settlement and expected.reservation.approval.remote:
            return self._revalidate(seal, settlement=True, bearer=True)
        return self._with_presenter(
            expected.reservation.approval,
            lambda: self._revalidate(seal, settlement=settlement, bearer=True),
        )

    def _acquire_bearer_inputs(self, context):
        """Compose this exact host's credential inputs inside its fresh read."""
        if context._owner._journal is not self or not context._provider_open:
            raise ToolInvocationJournalError("tool_bearer_dispatch_required")
        expected = self.inspect(context._seal)
        if expected.dispatch is None or expected.settlement is not None:
            raise ToolInvocationJournalError("tool_bearer_dispatch_required")
        return self._with_presenter(
            expected.reservation.approval,
            lambda: self._revalidate(
                context._seal,
                bearer=True,
                bearer_context=context,
            ),
        )

    def _current_selectors(self, approval, require, settlement):
        from branespace.app.services.agents.tools.authority.admission import (
            FunctionToolAdmissionError,
        )
        from branespace.app.services.agents.tools.authority.grants import (
            model_release_grant_selectors,
            optional_role_grants,
        )

        selected = approval.payload["saved_profile_tool_binding_digest"]
        try:
            admission = require.__self__
            live = (
                admission._read_settlement_boundary
                if settlement
                else admission._read_current_boundary
            ).__self__
            grants = model_release_grant_selectors(admission, (selected,))
            from branespace.app.services.agents.tools.authority.binding_observation import (
                original_profile_configuration,
            )

            if original_profile_configuration(live._profile, consumer_local=True):
                native = optional_role_grants(
                    live._profile, live._binding.payload["agent_provider_plugin_id"]
                )
                if native is not None:
                    grants = tuple(dict.fromkeys((*grants, *(selector for selector, _ in native))))
        except FunctionToolAdmissionError:
            grants = ()  # Preserve the original validation order for an unavailable binding.
        from branespace.app.services.governance.connections.catalog.bindings import (
            PreparedRemoteFunctionTool,
        )

        tool = require.__self__._remote_tools.get(selected)
        catalog = None
        if type(tool) is PreparedRemoteFunctionTool and tool._catalog_connection_id is not None:
            catalog = tool.binding.payload["source_id"], tool._catalog_connection_id
        return grants, catalog

    def _selected_writer(self, operation, approval, *, settlement=False):
        from branespace.app.services.agents.tools.authority.admission import (
            FunctionToolRunAdmission,
        )

        require = self._require_settlement_current if settlement else self._require_current
        if (
            type(getattr(require, "__self__", None)) is not FunctionToolRunAdmission
            or getattr(self._transaction, "__func__", None) is not _TRANSACTION
            or getattr(self._storage.write, "__func__", None) is not _STORAGE_WRITE
            or not self._uses_selected_revalidation(settlement=settlement)
        ):
            return self._transaction(operation)
        grants, catalog = self._current_selectors(approval, require, settlement)
        return self._transaction(
            operation,
            tool_inputs=dict(
                approval_id=approval.payload["approval_id"],
                grants=grants,
                catalog=catalog,
            ),
        )

    def _revalidate(
        self, seal, *, settlement=False, bearer=False, bearer_context=None, provider_entry=None
    ):
        expected = self.inspect(seal)
        self._busy = True
        try:
            require = self._require_settlement_current if settlement else self._require_current
            if self._uses_selected_revalidation(settlement=settlement):
                grants, catalog = self._current_selectors(
                    expected.reservation.approval, require, settlement
                )
                boundary = self._storage._tool_revalidation_readback(
                    expected.reservation.payload["invocation_id"], grants, catalog=catalog
                )
            else:
                boundary = self._transaction("tool_revalidation")
            with boundary as phase:
                scope = phase.scope
                if (
                    require(
                        scope,
                        expected.reservation.approval,
                        phase=phase,
                        **({} if provider_entry is None else {"_provider_binding": provider_entry}),
                    )
                    is not None
                ):
                    raise ToolInvocationJournalError("tool_journal_currentness_invalid")
                if (
                    self._read_record(expected.reservation.payload["invocation_id"], phase=phase)
                    != expected
                ):
                    raise ToolInvocationJournalError("tool_journal_prefix_changed")
                if bearer:
                    if (
                        expected.dispatch is None
                        or expected.settlement is not None
                        or expected.reservation.approval.payload["authentication_class"]
                        not in {"static_bearer", "oauth_bearer"}
                    ):
                        raise ToolInvocationJournalError("tool_bearer_dispatch_required")
                    # No provider, vault or transport callback separates these
                    # current facts from the existing authority/prefix read.
                    phase.session.tool_invocations.require_oauth_fence(expected.reservation)
                if bearer_context is not None:
                    from branespace.app.services.governance.connections.execution.credentials import (
                        _read_bearer_inputs,
                    )

                    return _read_bearer_inputs(bearer_context, phase)
                if provider_entry is not None:
                    return provider_entry.finish(phase)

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
            with self._selected_writer(
                "tool_settlement", record.reservation.approval, settlement=True
            ) as phase:
                scope = phase.scope
                if (
                    observation.payload["settlement"] == "succeeded"
                    or observation.payload["effect_certainty"] != "no_effect"
                ):
                    try:
                        if (
                            self._require_settlement_current(
                                scope, record.reservation.approval, phase=phase
                            )
                            is not None
                        ):
                            raise ToolInvocationJournalError("tool_journal_currentness_invalid")
                    except Exception:
                        raise ToolSettlementAuthorityUnavailable(
                            "tool_settlement_authority_unavailable"
                        ) from None
                command = ToolInvocationSettleCommand.capture(
                    self._history,
                    record,
                    observation=observation,
                    response_admission_digest=response_admission_digest,
                    result_bytes=result_bytes,
                    settled_at=self._now(),
                )
                settled = phase.session.tool_invocations.apply_command(command, scope=scope)
            if self._read_record(record.reservation.payload["invocation_id"]) != settled:
                raise ToolInvocationJournalError("tool_journal_settlement_readback_uncertain")
            self._stopped = settled.settlement["recovery"] == "stop"
            self._records[record.reservation.payload["invocation_id"]] = settled
            self._dispatch_refusal = None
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
        self._dispatch_refusal = None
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

    def _reserve_record(self, phase, operation_fields, oauth_fences):
        command = ToolInvocationReserveCommand.capture(
            self._history,
            operation_fields,
            expected_oauth_fences=oauth_fences,
        )
        return phase.session.tool_invocations.apply_command(command, scope=phase.scope)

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
            or any(
                getattr(getattr(admission, name), "__func__", None) is not original
                for name, original in admission_methods
            )
        ):
            return False
        boundary = (
            admission._read_settlement_boundary if settlement else admission._read_current_boundary
        )
        live = getattr(boundary, "__self__", None)
        return (
            type(live) is FunctionToolRunCurrentness
            and getattr(boundary, "__func__", None) is currentness_methods[index][1]
            and all(
                getattr(getattr(live, name), "__func__", None) is original
                for name, original in currentness_methods
            )
            and admission._storage is self._storage
            and live._storage is self._storage
            and admission._history == self._history == self._storage.history
            and admission._run_id == self._run_id == live._run.id
            and admission._worker_generation == self._worker_generation
            and admission._binding is live._binding
            and admission._execution_facts == live._execution_facts
        )


_BEARER_READ_IMPLEMENTATIONS = tuple(
    (name, getattr(FunctionToolInvocationJournal, name))
    for name in (
        "_acquire_bearer_inputs",
        "_revalidate",
        "_with_presenter",
        "_check",
        "inspect",
        "_read_record",
        "_require_storage",
        "_uses_selected_revalidation",
        "revalidate_bearer",
    )
)
_BEARER_CALLBACK_GATE = plugin_runtime_callback_gate
_REQUIRE_STORAGE = FunctionToolInvocationJournal._require_storage
_TRANSACTION = FunctionToolInvocationJournal._transaction
_STORAGE_WRITE = RunStorage.write
