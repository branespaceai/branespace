"""Closed metadata-only inspection values for ADR-123 sequential Runs."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, final

from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AGENT_RUN_SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE,
    AGENT_RUN_SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
    AGENT_RUN_SEQUENTIAL_INSPECTION_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_MAX_MOVE_PAGE_SIZE,
    AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
    AGENT_RUN_SEQUENTIAL_MOVE_INSPECTION_ITEM_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_MOVE_PAGE_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
    CANCELLATION_REASONS,
    FAILURE_REASONS,
    MOVE_TYPES,
    AgentRunSequentialContractValidationError,
    enum,
    exact_array,
    exact_object,
    freeze,
    integer,
    literal,
    optional_uuid,
    profile,
    schema,
    sha256,
    uuid,
)

_INSPECTION_FIELDS = frozenset(
    {"schema_id", "schema_version", "classification", "reason_code", "record"}
)
_INSPECTION_RECORD_FIELDS = frozenset(
    {
        "invocation_id",
        "job_id",
        "run_id",
        "execution_profile",
        "memory_mode",
        "job_state",
        "run_state",
        "binding_digest",
        "authority_scope_digest",
        "delegation_id",
        "delegation_scope_digest",
        "delegation_state",
        "delegation_revision",
        "delegation_terminal_reason",
        "worker_custody_state",
        "agent_worker_trust_class",
        "plugin_code_containment",
        "move_count",
        "active_move_id",
        "active_move_sequence",
        "pending_computer_approval_id",
        "pending_computer_approval_state",
        "success_trace_event_id",
        "terminal_closure_event_id",
        "observation_lane_state",
        "resource_quarantined",
        "move_page",
    }
)
_MOVE_PAGE_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "job_id",
        "run_id",
        "after_sequence",
        "page_limit",
        "observed_total",
        "items",
        "next_after_sequence",
    }
)
_MOVE_ITEM_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "move_id",
        "sequence",
        "move_type",
        "state",
        "selection_event_id",
        "intent_event_id",
        "started_event_id",
        "terminal_event_id",
        "trace_event_id",
        "relation_id",
        "validation_state",
        "reason_code",
    }
)


@dataclass(frozen=True, slots=True, repr=False)
class _InspectionValue:
    payload: Mapping[str, Any] = field(repr=False)

    def __repr__(self) -> str:
        return f"<{type(self).__name__}>"


@final
@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialMoveInspectionItem(_InspectionValue):
    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_sequential_move_inspection_item_payload(self.payload),
        )


@final
@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialMovePage(_InspectionValue):
    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_sequential_move_page_payload(self.payload),
        )


@final
@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialInspection(_InspectionValue):
    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_sequential_inspection_payload(self.payload),
        )


def validate_agent_run_sequential_move_inspection_item_payload(
    payload: Any,
) -> Mapping[str, Any]:
    value = exact_object(payload, _MOVE_ITEM_FIELDS, "Move inspection item")
    schema(value, AGENT_RUN_SEQUENTIAL_MOVE_INSPECTION_ITEM_SCHEMA_ID)
    uuid("move_id", value["move_id"])
    integer("sequence", value["sequence"], minimum=1)
    move_type = enum("move_type", value["move_type"], MOVE_TYPES)
    state = enum("state", value["state"], {"running", "completed", "failed"})
    ids = {
        name: optional_uuid(name, value[name])
        for name in (
            "selection_event_id",
            "intent_event_id",
            "started_event_id",
            "terminal_event_id",
            "trace_event_id",
            "relation_id",
        )
    }
    selection = ids["selection_event_id"]
    intent = ids["intent_event_id"]
    started = ids["started_event_id"]
    terminal = ids["terminal_event_id"]
    trace = ids["trace_event_id"]
    relation = ids["relation_id"]
    non_null_ids = tuple(item for item in ids.values() if item is not None)
    if len(non_null_ids) != len(set(non_null_ids)):
        raise AgentRunSequentialContractValidationError("Move inspection fact ids must be unique.")
    validation_state = value["validation_state"]
    reason = value["reason_code"]
    native_tool = move_type in {
        AGENT_RUN_SEQUENTIAL_IMAGE_GENERATION_MOVE_TYPE,
        AGENT_RUN_SEQUENTIAL_WEB_SEARCH_MOVE_TYPE,
    }
    if move_type != AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE and any(
        item is not None for item in (selection, started)
    ):
        raise AgentRunSequentialContractValidationError("non-model Move contains model-only facts.")
    if (
        not native_tool
        and move_type != AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE
        and (trace is not None)
    ):
        raise AgentRunSequentialContractValidationError(
            "Memory/computer Move contains a trace fact."
        )
    if native_tool and terminal is not None:
        raise AgentRunSequentialContractValidationError(
            "native-tool Move contains a separate terminal fact."
        )
    if state == "completed":
        if move_type == AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE:
            required = (selection, intent, started, terminal, trace, relation)
        elif native_tool:
            required = (intent, trace, relation)
        else:
            required = (intent, terminal, relation)
        if any(item is None for item in required):
            raise AgentRunSequentialContractValidationError(
                "completed Move is missing mandatory facts."
            )
        literal("validation_state", validation_state, "valid")
        if reason is not None:
            raise AgentRunSequentialContractValidationError(
                "completed Move reason_code must be null."
            )
    elif state == "failed":
        if move_type == AGENT_RUN_SEQUENTIAL_COMPUTER_EXECUTION_MOVE_TYPE:
            raise AgentRunSequentialContractValidationError(
                "failed computer Move is not representable in this profile."
            )
        if intent is None or relation is not None:
            raise AgentRunSequentialContractValidationError("failed Move fact shape is invalid.")
        if move_type == AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE and (
            selection is None
            or (terminal is not None and started is None)
            or (trace is not None and terminal is None)
        ):
            raise AgentRunSequentialContractValidationError(
                "failed model Move fact order is invalid."
            )
        if native_tool and trace is None:
            raise AgentRunSequentialContractValidationError(
                "failed native-tool Move requires its invocation trace."
            )
        literal("validation_state", validation_state, "valid")
        literal("reason_code", reason, "failed_tail")
    elif move_type != AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE:
        if intent is None or any(item is not None for item in (terminal, trace, relation)):
            raise AgentRunSequentialContractValidationError(
                "running non-model Move fact shape is invalid."
            )
        literal("validation_state", validation_state, "incomplete")
        literal("reason_code", reason, "move_in_progress")
    else:
        if selection is None or intent is None or relation is not None:
            raise AgentRunSequentialContractValidationError(
                "running model Move base facts are invalid."
            )
        if started is None:
            if terminal is not None or trace is not None:
                raise AgentRunSequentialContractValidationError(
                    "running model Move fact order is invalid."
                )
            expected_reason = "move_in_progress"
        elif terminal is None:
            if trace is not None:
                raise AgentRunSequentialContractValidationError(
                    "running model Move fact order is invalid."
                )
            expected_reason = "move_in_progress"
        elif trace is None:
            expected_reason = "model_trace_pending"
        else:
            expected_reason = "model_move_terminalization_pending"
        literal("validation_state", validation_state, "incomplete")
        literal("reason_code", reason, expected_reason)
    return freeze(value)


def validate_agent_run_sequential_move_page_payload(payload: Any) -> Mapping[str, Any]:
    value = exact_object(payload, _MOVE_PAGE_FIELDS, "Move page")
    schema(value, AGENT_RUN_SEQUENTIAL_MOVE_PAGE_SCHEMA_ID)
    uuid("job_id", value["job_id"])
    uuid("run_id", value["run_id"])
    after = integer("after_sequence", value["after_sequence"], minimum=0)
    limit = integer(
        "page_limit",
        value["page_limit"],
        minimum=1,
        maximum=AGENT_RUN_SEQUENTIAL_MAX_MOVE_PAGE_SIZE,
    )
    total = integer("observed_total", value["observed_total"], minimum=0)
    items = exact_array(value["items"], "Move page items")
    expected_count = min(limit, max(0, total - after))
    if len(items) != expected_count:
        raise AgentRunSequentialContractValidationError(
            "Move page item cardinality is inconsistent with its snapshot."
        )
    normalized: list[Mapping[str, Any]] = []
    for offset, item in enumerate(items, start=1):
        exact_item = validate_agent_run_sequential_move_inspection_item_payload(item)
        literal("sequence", exact_item["sequence"], after + offset)
        normalized.append(exact_item)
    expected_next = (
        normalized[-1]["sequence"] if normalized and normalized[-1]["sequence"] < total else None
    )
    next_after = value["next_after_sequence"]
    if next_after is not None:
        integer("next_after_sequence", next_after, minimum=1)
    if next_after != expected_next:
        raise AgentRunSequentialContractValidationError(
            "next_after_sequence is inconsistent with the page."
        )
    value["items"] = normalized
    return freeze(value)


def validate_agent_run_sequential_inspection_payload(payload: Any) -> Mapping[str, Any]:
    value = exact_object(payload, _INSPECTION_FIELDS, "sequential inspection")
    schema(value, AGENT_RUN_SEQUENTIAL_INSPECTION_SCHEMA_ID)
    classification = enum(
        "classification",
        value["classification"],
        {
            "running",
            "completed",
            "failed",
            "cancelled",
            "outcome_unknown",
            "invalid",
            "unavailable",
        },
    )
    record = value["record"]
    if classification in {"invalid", "unavailable"}:
        if record is not None:
            raise AgentRunSequentialContractValidationError(
                "invalid/unavailable inspection must not expose a record."
            )
        literal(
            "reason_code",
            value["reason_code"],
            "structural_invalid" if classification == "invalid" else "inspection_unavailable",
        )
        return freeze(value)
    if record is None:
        raise AgentRunSequentialContractValidationError(
            "canonical inspection classification requires a record."
        )
    normalized = _validate_inspection_record(record, classification=classification)
    _validate_inspection_reason(
        classification=classification,
        reason=value["reason_code"],
        record=normalized,
    )
    value["record"] = normalized
    return freeze(value)


def _validate_inspection_record(record: Any, *, classification: str) -> Mapping[str, Any]:
    value = exact_object(record, _INSPECTION_RECORD_FIELDS, "inspection record")
    for field_name in ("invocation_id", "job_id", "run_id", "delegation_id"):
        uuid(field_name, value[field_name])
    profile(value)
    mode = enum("memory_mode", value["memory_mode"], {"disabled", "bound"})
    job_state = enum(
        "job_state", value["job_state"], {"running", "completed", "failed", "cancelled"}
    )
    run_state = enum(
        "run_state", value["run_state"], {"running", "completed", "failed", "cancelled"}
    )
    expected_state = (
        "running" if classification in {"running", "outcome_unknown"} else classification
    )
    if job_state != expected_state or run_state != expected_state:
        raise AgentRunSequentialContractValidationError(
            "inspection lifecycle states contradict classification."
        )
    sha256("binding_digest", value["binding_digest"])
    sha256("authority_scope_digest", value["authority_scope_digest"])
    sha256("delegation_scope_digest", value["delegation_scope_digest"])
    delegation = enum(
        "delegation_state",
        value["delegation_state"],
        {"active", "exhausted", "expired", "revoked", "closed", "quarantined"},
    )
    integer("delegation_revision", value["delegation_revision"], minimum=1)
    terminal_reason = value["delegation_terminal_reason"]
    if terminal_reason is not None:
        enum(
            "delegation_terminal_reason",
            terminal_reason,
            {
                "run_completed",
                "run_failed",
                "run_cancelled",
                "computer_outcome_unknown",
            },
        )
    expected_delegation = {
        "completed": ("closed", "run_completed"),
        "failed": ("closed", "run_failed"),
        "cancelled": ("closed", "run_cancelled"),
    }.get(classification)
    if expected_delegation is not None:
        if (delegation, terminal_reason) != expected_delegation:
            raise AgentRunSequentialContractValidationError(
                "inspection delegation terminal shape is invalid."
            )
    elif classification == "running":
        if (
            delegation not in {"active", "exhausted", "expired", "revoked"}
            or terminal_reason is not None
        ):
            raise AgentRunSequentialContractValidationError(
                "running inspection delegation shape is invalid."
            )
    elif delegation == "quarantined":
        literal("delegation_terminal_reason", terminal_reason, "computer_outcome_unknown")
    elif delegation == "closed" or terminal_reason is not None:
        raise AgentRunSequentialContractValidationError(
            "unknown inspection delegation shape is invalid."
        )
    custody = enum(
        "worker_custody_state",
        value["worker_custody_state"],
        {"not_started_current", "active_current", "terminated_proven", "unproven"},
    )
    if classification in {"completed", "failed", "cancelled"} and custody != "terminated_proven":
        raise AgentRunSequentialContractValidationError(
            "terminal inspection requires proven worker termination."
        )
    if classification == "running" and custody not in {"not_started_current", "active_current"}:
        raise AgentRunSequentialContractValidationError(
            "running inspection requires the current owner."
        )
    literal("agent_worker_trust_class", value["agent_worker_trust_class"], "trusted_local_plugin")
    literal("plugin_code_containment", value["plugin_code_containment"], "none")
    move_count = integer("move_count", value["move_count"], minimum=0)
    active_id = optional_uuid("active_move_id", value["active_move_id"])
    active_sequence = value["active_move_sequence"]
    if (active_id is None) != (active_sequence is None):
        raise AgentRunSequentialContractValidationError("active Move fields are inconsistent.")
    if active_sequence is not None:
        integer("active_move_sequence", active_sequence, minimum=1, maximum=move_count)
    if classification in {"completed", "failed", "cancelled"} and active_id is not None:
        raise AgentRunSequentialContractValidationError(
            "terminal inspection forbids an active Move."
        )
    pending_id = optional_uuid(
        "pending_computer_approval_id", value["pending_computer_approval_id"]
    )
    pending_state = value["pending_computer_approval_state"]
    if (pending_id is None) != (pending_state is None):
        raise AgentRunSequentialContractValidationError(
            "pending computer approval fields are inconsistent."
        )
    if pending_state is not None:
        enum("pending_computer_approval_state", pending_state, {"prepared", "approved"})
        if classification != "running" or active_id is not None:
            raise AgentRunSequentialContractValidationError(
                "pending computer approval is unavailable in this inspection shape."
            )
    trace = optional_uuid("success_trace_event_id", value["success_trace_event_id"])
    closure = optional_uuid("terminal_closure_event_id", value["terminal_closure_event_id"])
    if (trace is not None) != (classification == "completed"):
        raise AgentRunSequentialContractValidationError(
            "success trace presence contradicts classification."
        )
    if (closure is not None) != (classification in {"failed", "cancelled"}):
        raise AgentRunSequentialContractValidationError(
            "terminal closure presence contradicts classification."
        )
    lane = enum(
        "observation_lane_state",
        value["observation_lane_state"],
        {"disabled", "in_progress", "succeeded", "failed", "outcome_unknown", "not_recorded"},
    )
    if (mode == "disabled") != (lane == "disabled"):
        raise AgentRunSequentialContractValidationError(
            "Memory mode and observation lane are inconsistent."
        )
    if classification in {"running", "outcome_unknown"} and lane not in {
        "disabled",
        "not_recorded",
    }:
        raise AgentRunSequentialContractValidationError(
            "nonterminal Run has an impossible observation lane."
        )
    if type(value["resource_quarantined"]) is not bool:
        raise AgentRunSequentialContractValidationError("resource_quarantined must be a Boolean.")
    if delegation == "quarantined" and value["resource_quarantined"] is not True:
        raise AgentRunSequentialContractValidationError(
            "quarantined delegation requires the shared quarantine projection."
        )
    page = validate_agent_run_sequential_move_page_payload(value["move_page"])
    if (
        page["job_id"] != value["job_id"]
        or page["run_id"] != value["run_id"]
        or page["observed_total"] != move_count
    ):
        raise AgentRunSequentialContractValidationError(
            "inspection Move page does not match its record."
        )
    value["move_page"] = page
    return freeze(value)


def _validate_inspection_reason(
    *,
    classification: str,
    reason: Any,
    record: Mapping[str, Any],
) -> None:
    if classification == "running":
        literal(
            "reason_code",
            reason,
            "cancellation_in_progress"
            if record["delegation_state"] == "revoked"
            else "run_in_progress",
        )
    elif classification == "completed":
        if reason is not None:
            raise AgentRunSequentialContractValidationError(
                "completed inspection reason_code must be null."
            )
    elif classification == "failed":
        enum("reason_code", reason, FAILURE_REASONS)
    elif classification == "cancelled":
        enum("reason_code", reason, CANCELLATION_REASONS)
    else:
        enum(
            "reason_code",
            reason,
            {
                "computer_effect_outcome_unknown",
                "role_effect_outcome_unknown",
                "worker_custody_unproven",
                "commit_or_readback_unknown",
            },
        )
