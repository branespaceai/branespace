"""Content-free diagnostics for failed Run boundaries."""

import logging
import math
import time
from contextlib import suppress

from branespace.app.runtime.agent_worker.diagnostic_capture import failure_diagnostic_extra
from branespace.app.runtime.agent_worker.diagnostics import (
    capture_host_exception_families,
    capture_host_failure,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback_contracts import (
    _CALLBACK_FAILURE_REASONS,
)

_LOGGER = logging.getLogger(__name__)


def diagnostic_monotonic():
    """A diagnostic clock failure never alters execution or settlement."""
    with suppress(BaseException):
        value = time.monotonic()
        if type(value) is float and math.isfinite(value):
            return value
    return None


def diagnostic_elapsed(started, ended=None):
    with suppress(BaseException):
        if ended is None:
            ended = diagnostic_monotonic()
        if type(started) is float and type(ended) is float and ended >= started:
            return ended - started
    return None


def report_run_failure(
    *,
    turn_id=None,
    challenge_id=None,
    run_id=None,
    stage,
    error=None,
    invocation_id=None,
    tool_phase=None,
    elapsed_seconds=None,
    phase_seconds=None,
    provider_call_inclusive_seconds=None,
    provider_returned=False,
    tool_response_code=None,
    memory_failure_reason=None,
    worker_operation=None,
):
    """Keep bounded host locations without exception prose, locals or plugin paths."""
    with suppress(Exception):
        if stage not in {
            "roles",
            "submission",
            "context",
            "initial",
            "consumption",
            "execution",
            "initialization",
            "credential_preparation",
            "artifact_approval",
            "memory_recall",
        }:
            return
        sites, database_errors = capture_host_failure(error)
        timing = ""
        if stage == "execution" and worker_operation in {
            "seal_base",
            "seal_transient",
            "skill_catalog",
            "skill_read",
            "memory_recall",
            "model_inference",
            "computer_execution",
            "image_generation",
            "web_search",
        }:
            timing = f" worker_operation={worker_operation}"
        if stage == "memory_recall":
            reason = (
                memory_failure_reason
                if type(memory_failure_reason) is str
                and memory_failure_reason in _CALLBACK_FAILURE_REASONS
                else "unavailable"
            )
            timing = f" invocation={invocation_id} memory_reason={reason}"
        if tool_phase in {
            "preparation",
            "provider_admission",
            "provider_call",
            "response_validation",
            "settlement_currentness",
            "settlement",
        }:
            timing = f" invocation={invocation_id} tool_phase={tool_phase}"
            for name, value in (
                ("elapsed_seconds", elapsed_seconds),
                ("phase_seconds", phase_seconds),
                ("provider_call_inclusive_seconds", provider_call_inclusive_seconds),
            ):
                safe = (
                    f"{value:.6f}"
                    if type(value) in (int, float) and math.isfinite(value) and value >= 0
                    else "unavailable"
                )
                timing += f" {name}={safe}"
            timing += f" provider_returned={'true' if provider_returned is True else 'false'}"
            if type(tool_response_code) is str and tool_response_code in {
                "succeeded",
                "provider_unavailable",
                "tool_rejected",
                "tool_failed",
                "response_invalid",
                "authorization_required",
                "credential_reflection_blocked",
            }:
                timing += f" tool_response_code={tool_response_code}"
        _LOGGER.warning(
            "agent_run_failure turn=%s challenge=%s stage=%s run=%s "
            "host_sites=%s database_errors=%s%s",
            turn_id,
            challenge_id,
            stage,
            run_id,
            sites,
            database_errors,
            timing,
            extra=failure_diagnostic_extra(
                "run",
                turn_id=turn_id,
                challenge_id=challenge_id,
                run_id=run_id,
                stage=stage,
                host_sites=sites,
                database_errors=database_errors,
                exception_families=capture_host_exception_families(error),
                invocation_id=invocation_id,
                tool_phase=tool_phase,
                tool_response_code=tool_response_code,
                memory_failure_reason=memory_failure_reason,
                worker_operation=worker_operation,
            ),
        )
