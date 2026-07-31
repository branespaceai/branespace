"""Test-only own-plugin SQLite membrane for the closed Memory Gate A proof.

The selected provider fixture runs as trusted same-process Python. Revocation,
name-mangled callbacks, SQLite authorizers, and resource budgets constrain the proof
protocol; they are not containment against deliberate Python reflection. File identity
checks likewise assume no adversarial concurrent filesystem mutation.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from tests.system.memory.acceptance.memory_gate_a_database_bindings import (
    SealedMemoryGateADatabaseBinding,
)
from tests.system.memory.acceptance.memory_gate_a_database_transactions import (
    MemoryGateADatabaseInvocationSnapshot,
    MemoryGateAOwnDatabaseContext,
    MemoryGateAProviderInvocationResult,
    _MemoryGateADatabaseController,
    validate_memory_gate_a_provider_acknowledgement,
)
from tests.system.memory.acceptance.memory_gate_a_database_validation import (
    MEMORY_GATE_A_READ_MODE,
    MEMORY_GATE_A_WRITE_MODE,
    MemoryGateADatabaseFaultHook,
    MemoryGateADatabaseMode,
    _KnownDatabaseFailure,
    _required_text,
    _snapshot_inert,
)


def invoke_memory_gate_a_provider(
    *,
    binding: SealedMemoryGateADatabaseBinding,
    mode: MemoryGateADatabaseMode,
    handler: Callable[[Any, MemoryGateAOwnDatabaseContext], Any],
    request: Any,
    delivery_key: str | None = None,
    payload_digest: str | None = None,
    fault_hook: MemoryGateADatabaseFaultHook | None = None,
    cancelled: Callable[[], bool] | None = None,
    revalidate: Callable[[], None] | None = None,
) -> MemoryGateAProviderInvocationResult:
    """Invoke the already-selected provider and validate its exact acknowledgement."""

    if type(binding) is not SealedMemoryGateADatabaseBinding:
        raise TypeError("binding must be an exact SealedMemoryGateADatabaseBinding.")
    if mode not in {MEMORY_GATE_A_READ_MODE, MEMORY_GATE_A_WRITE_MODE}:
        raise ValueError("mode is invalid.")
    if not callable(handler):
        raise TypeError("handler must be callable.")
    if mode == MEMORY_GATE_A_READ_MODE:
        if delivery_key is not None or payload_digest is not None:
            raise ValueError("read mode must not receive delivery evidence.")
    else:
        _required_text("delivery_key", delivery_key)
        _required_text("payload_digest", payload_digest)
    if fault_hook is not None and not callable(fault_hook):
        raise TypeError("fault_hook must be callable.")
    if cancelled is not None and not callable(cancelled):
        raise TypeError("cancelled must be callable.")
    if revalidate is not None and not callable(revalidate):
        raise TypeError("revalidate must be callable.")
    try:
        controller = _MemoryGateADatabaseController(
            binding=binding,
            mode=mode,
            delivery_key=delivery_key,
            payload_digest=payload_digest,
            fault_hook=fault_hook,
            cancelled=cancelled,
            revalidate=revalidate,
        )
    except _KnownDatabaseFailure:
        return MemoryGateAProviderInvocationResult(
            invocation_state="failed",
            acknowledgement=None,
            database=MemoryGateADatabaseInvocationSnapshot(
                mode=mode,
                state="failed",
                poisoned=True,
                evidence=None,
            ),
        )
    provider_context = MemoryGateAOwnDatabaseContext(controller.with_own_database)
    acknowledgement: Any | None = None
    try:
        controller._require_not_cancelled()
        controller._require_revalidated()
        raw_acknowledgement = handler(request, provider_context)
        acknowledgement = _snapshot_inert(raw_acknowledgement)
    except BaseException:
        acknowledgement = None
    finally:
        provider_context._revoke()
    snapshot = controller.freeze_and_revoke()

    if snapshot.state == "outcome_unknown":
        return MemoryGateAProviderInvocationResult(
            invocation_state="outcome_unknown",
            acknowledgement=None,
            database=snapshot,
        )
    if not validate_memory_gate_a_provider_acknowledgement(
        snapshot=snapshot,
        acknowledgement=acknowledgement,
    ):
        return MemoryGateAProviderInvocationResult(
            invocation_state="failed",
            acknowledgement=None,
            database=snapshot,
        )
    return MemoryGateAProviderInvocationResult(
        invocation_state="completed",
        acknowledgement=dict(acknowledgement),
        database=snapshot,
    )
