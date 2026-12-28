from __future__ import annotations

from branespace.app.cli.presenters.rendering_values import print_sanitized_fields
from branespace.app.cli.presenters.rendering_values import (
    sanitized_output_value as sanitized_memory_revectorization_output_value,
)
from branespace.app.services.memory.revectorizations import (
    MemoryRevectorizationCancelResult,
    MemoryRevectorizationStartResult,
    MemoryRevectorizationStatusResult,
)


def print_memory_revectorization_start_result(
    result: MemoryRevectorizationStartResult,
) -> None:
    state = sanitized_memory_revectorization_start_state(result.result_state)
    print(f"Branespace home: {sanitized_memory_revectorization_output_value(result.app_home)}")
    print(f"Memory revectorization start: {state}")
    print(f"reason: {sanitized_memory_revectorization_start_reason(state, result.result_reason)}")
    print_sanitized_fields(
        result,
        "command_name",
        "command_origin",
        "capability_name",
        "requested_provider_id",
        "memory_scope_id",
        "expected_settings_revision",
    )
    if result.approval_digest is not None:
        print(
            f"source_model: {sanitized_memory_revectorization_output_value(result.source_model_id)}"
        )
        print(
            f"target_provider: {sanitized_memory_revectorization_output_value(result.target_provider_id)}"
        )
        print(
            f"target_model: {sanitized_memory_revectorization_output_value(result.target_model_id)}"
        )
        print(f"external_egress: {str(result.external_egress).lower()}")
        print(
            f"approval_digest: {sanitized_memory_revectorization_output_value(result.approval_digest)}"
        )
        print(
            "Approval permits this collection rebuild and Memory's use of this exact embedding model."
        )
    print_sanitized_fields(result, "job_id", "job_state")


def print_memory_revectorization_cancel_result(
    result: MemoryRevectorizationCancelResult,
) -> None:
    state = sanitized_memory_revectorization_cancel_state(result.result_state)
    print(f"Branespace home: {sanitized_memory_revectorization_output_value(result.app_home)}")
    print(f"Memory revectorization cancel: {state}")
    print(f"reason: {sanitized_memory_revectorization_cancel_reason(state, result.result_reason)}")
    print_sanitized_fields(
        result,
        "command_name",
        "command_origin",
        "capability_name",
        "requested_job_id",
        "requested_provider_id",
        "memory_scope_id",
        "job_id",
        "job_state",
        "authorization_state",
    )


def print_memory_revectorization_status_result(
    result: MemoryRevectorizationStatusResult,
) -> None:
    state = sanitized_memory_revectorization_status_state(result.result_state)
    print(f"Memory revectorization status: {state}")
    print(f"reason: {sanitized_memory_revectorization_status_reason(state)}")
    print_sanitized_fields(
        result,
        "job_id",
        "job_type",
        "job_state",
        "memory_provider_id",
        "memory_provider_plugin_id",
        "memory_scope_id",
        "desired_settings_revision",
        "target_embedding_provider_id",
        "target_embedding_model_id",
        "target_vector_space_digest",
        "authorization_state",
        "created_at",
        "updated_at",
    )


def memory_revectorization_start_cli_succeeded(
    result: MemoryRevectorizationStartResult,
    *,
    status: MemoryRevectorizationStatusResult | None,
) -> bool:
    if status is not None:
        return status.result_state == "found" and status.job_state == "completed"
    return result.result_state in {"completed", "no_generation"}


def memory_revectorization_cancel_cli_succeeded(
    result: MemoryRevectorizationCancelResult,
    *,
    status: MemoryRevectorizationStatusResult | None,
) -> bool:
    if status is not None:
        return status.result_state == "found" and status.job_state in {
            "completed",
            "failed",
            "cancelled",
        }
    return result.result_state == "already_terminal" and result.job_state in {
        "completed",
        "failed",
        "cancelled",
    }


def sanitized_memory_revectorization_start_state(state: str) -> str:
    if state in {
        "ready",
        "compatible",
        "consent_required",
        "queued",
        "completed",
        "no_generation",
        "input_invalid",
        "unavailable",
        "revision_conflict",
        "authority_denied",
        "conflict",
        "outcome_unknown",
    }:
        return state
    return "unavailable"


def sanitized_memory_revectorization_start_reason(state: str, reason: str) -> str:
    expected = {
        "ready": "Memory collection rebuild is ready for approval.",
        "compatible": "This Memory collection already uses compatible embeddings.",
        "consent_required": "Approve this collection and exact embedding target before rebuilding.",
        "queued": "Memory revectorization Job queued.",
        "completed": "Memory revectorization target is already active.",
        "no_generation": "Memory revectorization has no active generation.",
        "input_invalid": "Memory revectorization start input is invalid.",
        "unavailable": "Memory revectorization start is unavailable.",
        "revision_conflict": "Memory revectorization settings revision conflict.",
        "authority_denied": "Exact active model embedding authority is required.",
        "conflict": "A Memory revectorization build is already active.",
        "outcome_unknown": "Memory revectorization start outcome is unknown.",
    }[state]
    return reason if reason == expected else expected


def sanitized_memory_revectorization_cancel_state(state: str) -> str:
    if state in {
        "cancel_requested",
        "already_requested",
        "cutover_won",
        "already_terminal",
        "input_invalid",
        "unavailable",
        "outcome_unknown",
    }:
        return state
    return "unavailable"


def sanitized_memory_revectorization_cancel_reason(state: str, reason: str) -> str:
    expected = {
        "cancel_requested": "Memory revectorization cancellation requested.",
        "already_requested": "Memory revectorization cancellation was already requested.",
        "cutover_won": (
            "Memory revectorization cutover won; completion reconciliation is required."
        ),
        "already_terminal": "Memory revectorization Job is already terminal.",
        "input_invalid": "Memory revectorization cancellation input is invalid.",
        "unavailable": "Memory revectorization cancellation is unavailable.",
        "outcome_unknown": "Memory revectorization cancellation outcome is unknown.",
    }[state]
    return reason if reason == expected else expected


def sanitized_memory_revectorization_status_state(state: str) -> str:
    if state in {"found", "not_found", "input_invalid", "unavailable"}:
        return state
    return "unavailable"


def sanitized_memory_revectorization_status_reason(state: str) -> str:
    return {
        "found": "Memory revectorization status found.",
        "not_found": "Memory revectorization Job not found.",
        "input_invalid": "Memory revectorization status input is invalid.",
        "unavailable": "Memory revectorization status is unavailable.",
    }[state]
