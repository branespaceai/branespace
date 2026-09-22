"""Worker-visible closed values for ADR-123 sequential sessions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, final

from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AGENT_RUN_SEQUENTIAL_CALLBACK_ERROR_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
    AGENT_RUN_SEQUENTIAL_COMPUTER_PLAN_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_COMPUTER_PREDICATE_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_SIZE_SHADOW_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_MODEL_CALLBACK_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_WORKER_SETTINGS_SCHEMA_ID,
    CALLBACK_REASONS,
    CALLBACK_ROLES,
    AgentRunSequentialContractValidationError,
    canonical_limit,
    enum,
    exact_array,
    exact_object,
    freeze,
    integer,
    literal,
    require_unicode_scalars,
    required_true,
    schema,
    sha256,
    strict_json_snapshot,
    text,
    timestamp,
    validate_text_blocks,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionContractValidationError,
    validate_computer_execution_request_payload,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceBindingValidationError,
    parse_computer_resource_descriptor,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsValidationError,
    validate_plugin_settings_plugin_id,
    validate_plugin_settings_plugin_version,
    validate_plugin_settings_revision,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_RECALL_MAX_ITEM_COUNT,
    MEMORY_RECALL_MAX_ITEM_TEXT_CHARACTERS,
    MEMORY_RECALL_MAX_OUTPUT_UTF8_BYTES,
)
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray

AGENT_RUN_SEQUENTIAL_MAX_PLUGIN_SETTINGS_BYTES = 1_048_576
AGENT_RUN_SEQUENTIAL_MAX_MEMORY_SIZE_SHADOW_BYTES = 2_097_152
AGENT_RUN_SEQUENTIAL_MAX_MODEL_CALLBACK_RESULT_BYTES = 2_097_152
AGENT_RUN_SEQUENTIAL_MAX_PREDICATES = 16
AGENT_RUN_SEQUENTIAL_MAX_COMPUTER_ALLOWANCE = MAX_EXACT_INTEGER

_WORKER_SETTINGS_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "plugin_id",
        "plugin_version",
        "manifest_digest",
        "revision",
        "settings",
    }
)
_COMPUTER_PLAN_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "role_alias",
        "safe_resource_descriptor",
        "approved_cwd",
        "approved_predicates",
        "allowance_total",
        "delegation_expires_at",
        "principal_class",
        "computer_output_flow_id",
        "mediated_callbacks_only",
        "agent_worker_containment",
    }
)
_EXACT_EXECUTABLE_PREDICATE_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "predicate_ordinal",
        "approval_requirement",
        "predicate_kind",
        "executable",
    }
)
_ADVERTISED_SHELL_PREDICATE_FIELDS = frozenset(
    _EXACT_EXECUTABLE_PREDICATE_FIELDS
    | {
        "shell_profile_id",
        "executable_revision",
        "dialect_id",
        "arbitrary_shell_script",
    }
)
_MEMORY_RESULT_FIELDS = frozenset({"schema_id", "schema_version", "state", "items"})
_MEMORY_RESULT_ITEM_FIELDS = frozenset({"item_ordinal", "text", "handle"})
_MEMORY_SHADOW_ITEM_FIELDS = frozenset({"item_ordinal", "text", "handle_ordinal"})
_MODEL_CALLBACK_RESULT_FIELDS = frozenset({"schema_id", "schema_version", "output", "stop_reason"})
_CALLBACK_ERROR_FIELDS = frozenset({"schema_id", "schema_version", "role", "reason"})


@dataclass(frozen=True, slots=True, repr=False)
class _WorkerJsonValue:
    payload: Mapping[str, Any] = field(repr=False)

    def __repr__(self) -> str:
        return f"<{type(self).__name__}>"


@final
@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialWorkerSettings(_WorkerJsonValue):
    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_sequential_worker_settings_payload(self.payload),
        )


@final
@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialComputerPlan(_WorkerJsonValue):
    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_sequential_computer_plan_payload(self.payload),
        )


@final
@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialMemoryRecallSizeShadow(_WorkerJsonValue):
    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_sequential_memory_recall_size_shadow_payload(self.payload),
        )


@final
@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialModelCallbackResult(_WorkerJsonValue):
    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_sequential_model_callback_result_payload(self.payload),
        )


@final
@dataclass(frozen=True, slots=True, repr=False)
class AgentRunSequentialCallbackError(_WorkerJsonValue):
    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_sequential_callback_error_payload(self.payload),
        )


def validate_agent_run_sequential_worker_settings_payload(payload: Any) -> Mapping[str, Any]:
    value = exact_object(payload, _WORKER_SETTINGS_FIELDS, "worker settings")
    schema(value, AGENT_RUN_SEQUENTIAL_WORKER_SETTINGS_SCHEMA_ID)
    for field_name in ("plugin_id", "plugin_version"):
        if type(value[field_name]) is not str:
            raise AgentRunSequentialContractValidationError("worker settings identity is invalid.")
    if value["revision"] is not None and type(value["revision"]) is not str:
        raise AgentRunSequentialContractValidationError("worker settings identity is invalid.")
    try:
        value["plugin_id"] = validate_plugin_settings_plugin_id(value["plugin_id"])
        value["plugin_version"] = validate_plugin_settings_plugin_version(value["plugin_version"])
        value["revision"] = validate_plugin_settings_revision(value["revision"])
    except PluginSettingsValidationError as exc:
        raise AgentRunSequentialContractValidationError(
            "worker settings identity is invalid."
        ) from exc
    sha256("manifest_digest", value["manifest_digest"])
    settings = strict_json_snapshot(value["settings"], "settings")
    if type(settings) is not dict:
        raise AgentRunSequentialContractValidationError("settings must be an exact object.")
    if value["revision"] is None and settings:
        raise AgentRunSequentialContractValidationError(
            "null settings revision requires an empty settings object."
        )
    canonical_limit(
        settings,
        maximum=AGENT_RUN_SEQUENTIAL_MAX_PLUGIN_SETTINGS_BYTES,
        label="settings",
    )
    value["settings"] = settings
    return freeze(value)


def validate_agent_run_sequential_computer_plan_payload(payload: Any) -> Mapping[str, Any]:
    value = exact_object(payload, _COMPUTER_PLAN_FIELDS, "computer plan")
    schema(value, AGENT_RUN_SEQUENTIAL_COMPUTER_PLAN_SCHEMA_ID)
    literal("role_alias", value["role_alias"], "computer")
    literal("principal_class", value["principal_class"], "current_user")
    literal(
        "computer_output_flow_id",
        value["computer_output_flow_id"],
        AGENT_RUN_SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
    )
    required_true("mediated_callbacks_only", value["mediated_callbacks_only"])
    literal("agent_worker_containment", value["agent_worker_containment"], "none")
    try:
        descriptor = parse_computer_resource_descriptor(value["safe_resource_descriptor"])
    except ComputerResourceBindingValidationError as exc:
        raise AgentRunSequentialContractValidationError(
            "safe_resource_descriptor is invalid."
        ) from exc
    cwd = text("approved_cwd", value["approved_cwd"], maximum=4_096)
    predicates = exact_array(value["approved_predicates"], "approved_predicates")
    if not 1 <= len(predicates) <= AGENT_RUN_SEQUENTIAL_MAX_PREDICATES:
        raise AgentRunSequentialContractValidationError(
            "approved_predicates cardinality is invalid."
        )
    normalized: list[Mapping[str, Any]] = []
    executables: set[str] = set()
    shell_profiles = {item.shell_profile_id: item for item in descriptor.shell_profiles}
    for expected_ordinal, item in enumerate(predicates, start=1):
        if type(item) not in {dict, MappingProxyType}:
            raise AgentRunSequentialContractValidationError(
                "approved_predicates must contain exact objects."
            )
        kind = item.get("predicate_kind")
        if kind == "exact_executable":
            fields = _EXACT_EXECUTABLE_PREDICATE_FIELDS
            kind_literal = "exact_executable"
        elif kind == "advertised_shell":
            fields = _ADVERTISED_SHELL_PREDICATE_FIELDS
            kind_literal = "advertised_shell"
        else:
            fields = frozenset()
            kind_literal = ""
        predicate = exact_object(item, fields, "computer predicate")
        schema(predicate, AGENT_RUN_SEQUENTIAL_COMPUTER_PREDICATE_SCHEMA_ID)
        literal("predicate_ordinal", predicate["predicate_ordinal"], expected_ordinal)
        literal("predicate_kind", predicate["predicate_kind"], kind_literal)
        enum(
            "approval_requirement",
            predicate["approval_requirement"],
            {"run_delegated", "per_operation"},
        )
        executable = text("executable", predicate["executable"], maximum=4_096)
        if executable in executables:
            raise AgentRunSequentialContractValidationError(
                "approved_predicates repeat executable."
            )
        executables.add(executable)
        try:
            validate_computer_execution_request_payload(
                {
                    "schema_version": 1,
                    "executable": executable,
                    "arguments": [],
                    "cwd": cwd,
                },
                contract_id=descriptor.contract_id,
            )
        except ComputerExecutionContractValidationError as exc:
            raise AgentRunSequentialContractValidationError(
                "computer predicate path or approved_cwd is invalid."
            ) from exc
        if kind == "advertised_shell":
            for field_name in ("shell_profile_id", "executable_revision", "dialect_id"):
                text(field_name, predicate[field_name])
            profile = shell_profiles.get(predicate["shell_profile_id"])
            if profile is None or (
                profile.executable != executable
                or profile.executable_revision != predicate["executable_revision"]
                or profile.dialect_id != predicate["dialect_id"]
            ):
                raise AgentRunSequentialContractValidationError(
                    "advertised shell predicate does not match the resource descriptor."
                )
            required_true("arbitrary_shell_script", predicate["arbitrary_shell_script"])
        normalized.append(predicate)
    value["safe_resource_descriptor"] = descriptor.payload
    value["approved_cwd"] = cwd
    value["approved_predicates"] = normalized
    integer(
        "allowance_total",
        value["allowance_total"],
        minimum=1,
        maximum=AGENT_RUN_SEQUENTIAL_MAX_COMPUTER_ALLOWANCE,
    )
    timestamp("delegation_expires_at", value["delegation_expires_at"])
    return freeze(value)


@final
class AgentRunSequentialMemoryRecallResult:
    """Immutable non-JSON DTO containing exact private worker handles."""

    __slots__ = ("_memory_handle_type", "_payload")

    def __init__(self, payload: Any, *, memory_handle_type: type[Any]) -> None:
        self._payload = validate_agent_run_sequential_memory_recall_result_payload(
            payload,
            memory_handle_type=memory_handle_type,
        )
        self._memory_handle_type = memory_handle_type

    @property
    def payload(self) -> Mapping[str, Any]:
        return self._payload

    @property
    def size_shadow(self) -> Mapping[str, Any]:
        return agent_run_sequential_memory_recall_size_shadow(self)

    def __repr__(self) -> str:
        return "<AgentRunSequentialMemoryRecallResult>"


def validate_agent_run_sequential_memory_recall_result_payload(
    payload: Any,
    *,
    memory_handle_type: type[Any],
) -> Mapping[str, Any]:
    if type(memory_handle_type) is not type or memory_handle_type is object:
        raise AgentRunSequentialContractValidationError(
            "memory_handle_type must be one exact private handle class."
        )
    value = exact_object(payload, _MEMORY_RESULT_FIELDS, "Memory recall result")
    schema(value, AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_RESULT_SCHEMA_ID)
    state = enum("state", value["state"], {"empty", "contributed"})
    items = value["items"]
    if type(items) not in {list, tuple, FrozenJsonArray}:
        raise AgentRunSequentialContractValidationError(
            "Memory recall result items must be an exact array or worker tuple."
        )
    normalized, _ = _validate_memory_items(
        items,
        state=state,
        memory_handle_type=memory_handle_type,
    )
    return MappingProxyType(
        {
            "schema_id": value["schema_id"],
            "schema_version": value["schema_version"],
            "state": state,
            "items": tuple(MappingProxyType(item) for item in normalized),
        }
    )


def agent_run_sequential_memory_recall_size_shadow(
    result: AgentRunSequentialMemoryRecallResult,
) -> Mapping[str, Any]:
    if type(result) is not AgentRunSequentialMemoryRecallResult:
        raise AgentRunSequentialContractValidationError(
            "result must be an exact AgentRunSequentialMemoryRecallResult."
        )
    return validate_agent_run_sequential_memory_recall_size_shadow_payload(
        {
            "schema_id": AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_SIZE_SHADOW_SCHEMA_ID,
            "schema_version": 1,
            "state": result.payload["state"],
            "items": [
                {
                    "item_ordinal": item["item_ordinal"],
                    "text": item["text"],
                    "handle_ordinal": item["item_ordinal"],
                }
                for item in result.payload["items"]
            ],
        }
    )


def validate_agent_run_sequential_memory_recall_size_shadow_payload(
    payload: Any,
) -> Mapping[str, Any]:
    value = exact_object(payload, _MEMORY_RESULT_FIELDS, "Memory recall size shadow")
    schema(value, AGENT_RUN_SEQUENTIAL_MEMORY_RECALL_SIZE_SHADOW_SCHEMA_ID)
    state = enum("state", value["state"], {"empty", "contributed"})
    items = exact_array(value["items"], "Memory recall size shadow items")
    normalized, _ = _validate_memory_items(items, state=state, memory_handle_type=None)
    value["items"] = normalized
    canonical_limit(
        value,
        maximum=AGENT_RUN_SEQUENTIAL_MAX_MEMORY_SIZE_SHADOW_BYTES,
        label="Memory recall size shadow",
    )
    return freeze(value)


def _validate_memory_items(
    items: Sequence[Any],
    *,
    state: str,
    memory_handle_type: type[Any] | None,
) -> tuple[list[dict[str, Any]], int]:
    if len(items) > MEMORY_RECALL_MAX_ITEM_COUNT:
        raise AgentRunSequentialContractValidationError(
            "Memory recall item cardinality exceeds the role contract."
        )
    if (state == "empty") != (len(items) == 0):
        raise AgentRunSequentialContractValidationError(
            "Memory recall state and items are inconsistent."
        )
    normalized: list[dict[str, Any]] = []
    aggregate_bytes = 0
    handle_identities: set[int] = set()
    fields = (
        _MEMORY_RESULT_ITEM_FIELDS if memory_handle_type is not None else _MEMORY_SHADOW_ITEM_FIELDS
    )
    for expected_ordinal, item in enumerate(items):
        value = exact_object(item, fields, "Memory recall item")
        literal("item_ordinal", value["item_ordinal"], expected_ordinal)
        item_text = value["text"]
        if (
            type(item_text) is not str
            or not 1 <= len(item_text) <= MEMORY_RECALL_MAX_ITEM_TEXT_CHARACTERS
        ):
            raise AgentRunSequentialContractValidationError("Memory recall text is invalid.")
        require_unicode_scalars("Memory recall text", item_text)
        aggregate_bytes += len(item_text.encode("utf-8"))
        if aggregate_bytes > MEMORY_RECALL_MAX_OUTPUT_UTF8_BYTES:
            raise AgentRunSequentialContractValidationError(
                "Memory recall text exceeds the aggregate role limit."
            )
        if memory_handle_type is None:
            literal("handle_ordinal", value["handle_ordinal"], expected_ordinal)
        elif type(value["handle"]) is not memory_handle_type:
            raise AgentRunSequentialContractValidationError("Memory recall item handle is invalid.")
        elif id(value["handle"]) in handle_identities:
            raise AgentRunSequentialContractValidationError("Memory recall items repeat a handle.")
        else:
            handle_identities.add(id(value["handle"]))
        normalized.append(value)
    return normalized, aggregate_bytes


def validate_agent_run_sequential_model_callback_result_payload(
    payload: Any,
) -> Mapping[str, Any]:
    value = exact_object(payload, _MODEL_CALLBACK_RESULT_FIELDS, "model callback result")
    schema(value, AGENT_RUN_SEQUENTIAL_MODEL_CALLBACK_RESULT_SCHEMA_ID)
    value["output"] = validate_text_blocks(
        value["output"],
        label="model callback output",
        allow_empty_text=True,
    )
    stop_reason = value["stop_reason"]
    if stop_reason is not None:
        enum(
            "stop_reason",
            stop_reason,
            {"complete", "max_output_tokens", "provider_stopped"},
        )
    canonical_limit(
        value,
        maximum=AGENT_RUN_SEQUENTIAL_MAX_MODEL_CALLBACK_RESULT_BYTES,
        label="model callback result",
    )
    return freeze(value)


def validate_agent_run_sequential_callback_error_payload(payload: Any) -> Mapping[str, Any]:
    value = exact_object(payload, _CALLBACK_ERROR_FIELDS, "callback error")
    schema(value, AGENT_RUN_SEQUENTIAL_CALLBACK_ERROR_SCHEMA_ID)
    enum("role", value["role"], CALLBACK_ROLES)
    enum("reason", value["reason"], CALLBACK_REASONS)
    return freeze(value)
