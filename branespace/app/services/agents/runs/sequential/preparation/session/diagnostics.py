"""Content-free diagnostics for failed Run boundaries."""

import logging
import math
import time
from contextlib import suppress
from pathlib import Path

from branespace.app.services.agents.runs.sequential.memory.execution.callback_contracts import (
    _CALLBACK_FAILURE_REASONS,
)
from branespace.kernel.ports.substrate.storage import storage_error_identity

_LOGGER = logging.getLogger(__name__)
_CORE_PREFIX = str(Path(__file__).resolve().parents[7]) + "/"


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
        sites, database_errors, seen = [], [], set()
        current = error
        for _ in range(8):
            if current is None or id(current) in seen:
                break
            seen.add(id(current))
            identity = storage_error_identity(current)
            if identity is not None:
                name, code = identity
                diagnostic = name if code is None else f"{name}:{code}"
                if diagnostic not in database_errors:
                    database_errors.append(diagnostic)
            trace = current.__traceback__
            while trace is not None:
                filename = trace.tb_frame.f_code.co_filename
                if filename.startswith(_CORE_PREFIX):
                    module = filename[len(_CORE_PREFIX) :].removesuffix(".py").replace("/", ".")
                    site = f"{module}:{trace.tb_lineno}"
                    if site not in sites:
                        sites.append(site)
                trace = trace.tb_next
            current = current.__cause__ or current.__context__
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
        _LOGGER.warning(
            "agent_run_failure turn=%s challenge=%s stage=%s run=%s "
            "host_sites=%s database_errors=%s%s",
            turn_id,
            challenge_id,
            stage,
            run_id,
            ",".join(sites[-16:]) or "unavailable",
            ",".join(database_errors) or "unavailable",
            timing,
        )
