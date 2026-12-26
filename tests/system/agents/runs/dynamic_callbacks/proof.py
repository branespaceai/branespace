from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime.loading.runtime_loading import (
    load_plugin_runtime_providers,
)
from tests.system.agents.runs.dynamic_callbacks.controller import (
    DynamicAgentCallbackController,
    DynamicAgentProofContext,
)
from tests.system.agents.runs.dynamic_callbacks.operation import (
    PREPARATION_DENIED_REASON,
    DynamicAgentOperationPreparationDenied,
    DynamicAgentPreparationFixture,
    PreparedDynamicAgentOperation,
    prepare_fixture_operation,
    revalidate_dynamic_agent_operation,
)
from tests.system.agents.runs.dynamic_callbacks.proof_host import (
    DynamicAgentProofFaultHook,
    DynamicAgentProofHost,
)
from tests.system.agents.runs.dynamic_callbacks.proof_readback import (
    PROOF_ADMISSION_DENIED_REASON,
    PROOF_COMPLETED_REASON,
    PROOF_FAILED_REASON,
    PROOF_OUTCOME_UNKNOWN_REASON,
    PROOF_UNAVAILABLE_REASON,
    DynamicAgentProofInvocationResult,
    DynamicAgentProofKnownFailure,
    DynamicAgentProofOutcomeUnknown,
)


def invoke_dynamic_agent_callback_proof(
    fixture: DynamicAgentPreparationFixture,
    *,
    agent_handler: Callable[[Any, DynamicAgentProofContext], Any],
    request: Any = None,
    prepared: PreparedDynamicAgentOperation | None = None,
    fault_hook: DynamicAgentProofFaultHook | None = None,
) -> DynamicAgentProofInvocationResult:
    """Run one explicit, test-only dynamic callback proof operation."""

    app_home = fixture.app_home
    try:
        if not callable(agent_handler):
            raise DynamicAgentOperationPreparationDenied(PREPARATION_DENIED_REASON)
        operation = prepared or prepare_fixture_operation(fixture)
        revalidate_dynamic_agent_operation(app_home=app_home, prepared=operation)
        publication = load_plugin_runtime_providers(
            home=app_home, plugin_source_roots=(fixture.source_root,), included_plugin_ids=()
        )
    except Exception:
        return DynamicAgentProofInvocationResult(
            app_home=app_home,
            invocation_state="admission_denied",
            invocation_reason=PROOF_ADMISSION_DENIED_REASON,
            job_id=None,
            run_id=None,
            move_ids=(),
            completed_move_count=0,
        )

    # The handlers are test-owned. Admission still reads this home's actual
    # published runtime cursor and store history for the entire invocation.
    with publication:
        snapshot = replace(
            operation.runtime_snapshot, _publication_metadata=publication._publication_metadata
        )
        return _invoke_prepared(
            app_home=app_home,
            operation=replace(operation, runtime_snapshot=snapshot),
            agent_handler=agent_handler,
            request=request,
            fault_hook=fault_hook,
        )


def _invoke_prepared(
    *,
    app_home: Path,
    operation: PreparedDynamicAgentOperation,
    agent_handler: Callable[[Any, DynamicAgentProofContext], Any],
    request: Any,
    fault_hook: DynamicAgentProofFaultHook | None,
) -> DynamicAgentProofInvocationResult:
    host = DynamicAgentProofHost(
        app_home=app_home,
        prepared=operation,
        fault_hook=fault_hook,
    )
    try:
        host.initialize()
    except DynamicAgentProofOutcomeUnknown:
        return host.result(state="outcome_unknown", reason=PROOF_OUTCOME_UNKNOWN_REASON)
    except Exception:
        return host.result(state="unavailable", reason=PROOF_UNAVAILABLE_REASON)

    controller = DynamicAgentCallbackController(host.host_callback)
    host.bind_controller(controller)
    context = DynamicAgentProofContext(controller)
    handler_failed = False
    final_result: Any = None
    try:
        final_result = agent_handler(request, context)
    except Exception:
        handler_failed = True
    finally:
        snapshot = controller.freeze_and_revoke()

    if host.fatal_state == "outcome_unknown":
        return host.result(state="outcome_unknown", reason=PROOF_OUTCOME_UNKNOWN_REASON)
    fatal_result = any(result.fatal for result in snapshot.results)
    valid_final_result = (
        isinstance(final_result, Mapping)
        and set(final_result) == {"status"}
        and final_result.get("status") == "completed"
    )
    if (
        handler_failed
        or snapshot.poisoned
        or fatal_result
        or snapshot.callback_attempt_count != snapshot.callback_completed_count
        or not valid_final_result
    ):
        try:
            host.finalize_failure()
        except DynamicAgentProofOutcomeUnknown:
            return host.result(state="outcome_unknown", reason=PROOF_OUTCOME_UNKNOWN_REASON)
        return host.result(state="failed", reason=PROOF_FAILED_REASON)

    try:
        host.finalize_success()
    except DynamicAgentProofOutcomeUnknown:
        return host.result(state="outcome_unknown", reason=PROOF_OUTCOME_UNKNOWN_REASON)
    except DynamicAgentProofKnownFailure:
        try:
            host.finalize_failure()
        except DynamicAgentProofOutcomeUnknown:
            return host.result(state="outcome_unknown", reason=PROOF_OUTCOME_UNKNOWN_REASON)
        return host.result(state="failed", reason=PROOF_FAILED_REASON)
    except Exception:
        try:
            host.finalize_failure()
        except DynamicAgentProofOutcomeUnknown:
            return host.result(state="outcome_unknown", reason=PROOF_OUTCOME_UNKNOWN_REASON)
        return host.result(state="failed", reason=PROOF_FAILED_REASON)
    return host.result(state="completed", reason=PROOF_COMPLETED_REASON)


def proof_model_request(text: str) -> dict[str, object]:
    return {
        "schema_version": 1,
        "input": [{"type": "text", "text": text}],
    }
