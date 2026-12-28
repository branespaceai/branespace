from __future__ import annotations

import threading
from uuid import uuid4

from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
    HttpIdempotencyGateLease,
    PhysicalResourceGateAcquireState,
    PhysicalResourceGateOperationHandoff,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyScope,
)

_THREAD_TIMEOUT_SECONDS = 3.0
_PHYSICAL_LOCK_A = f"sha256:{'a' * 64}"
_PHYSICAL_LOCK_B = f"sha256:{'b' * 64}"


def _scope(*, authority_scope: str = "scope-a") -> CommandIdempotencyScope:
    return CommandIdempotencyScope(
        command_name="computer.executions.execute",
        command_origin="local.http",
        authority_scope=authority_scope,
        profile_namespace="computer.execute.direct_supervised.v1",
    )


def _operation_id() -> str:
    return str(uuid4())


def _acquire_http(gates: ComputerExecutionProcessGates, key: str) -> HttpIdempotencyGateLease:
    return gates.acquire_http_idempotency(scope=_scope(), idempotency_key=key)


def _acquire_physical(
    gates: ComputerExecutionProcessGates,
    *,
    physical_resource_lock_id: str = _PHYSICAL_LOCK_A,
    operation_id: str,
    http_idempotency_lease: object | None = None,
    claim: bool = True,
) -> tuple[object, PhysicalResourceGateOperationHandoff]:
    handoff = PhysicalResourceGateOperationHandoff()
    kwargs: dict[str, object] = {
        "physical_resource_lock_id": physical_resource_lock_id,
        "operation_id": operation_id,
        "handoff": handoff,
    }
    if http_idempotency_lease is not None:
        kwargs["http_idempotency_lease"] = http_idempotency_lease
    result = gates.try_acquire_physical_resource(**kwargs)  # type: ignore[arg-type]
    if result.state is PhysicalResourceGateAcquireState.ACQUIRED and claim:
        handoff.claim()
    return result, handoff


def _record_thread_call(
    call,
    *,
    result: list[object],
    done: threading.Event,
) -> None:
    try:
        result.append(call())
    except BaseException as exc:
        result.append(exc)
    finally:
        done.set()
