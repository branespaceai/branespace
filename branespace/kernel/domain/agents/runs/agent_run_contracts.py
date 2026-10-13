from __future__ import annotations

from collections.abc import Mapping
from dataclasses import (
    dataclass,
    field,
)
from typing import Any

from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    _AGENT_PROVIDER_AUTHORITY_FIELDS,
    AGENT_RUN_ACCEPTED_BOUND_MODEL_CALLBACK_ATTEMPTS,
    AGENT_RUN_AGENT_DIRECT_EGRESS_CLASS,
    AGENT_RUN_AGENT_PROVIDER_CLASS,
    AGENT_RUN_AGENT_PROVIDER_ROLE,
    AGENT_RUN_ALLOWED_COMMAND_ORIGIN,
    AGENT_RUN_AUTHORITY_SCOPE_FIELDS,
    AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID,
    AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_VERSION,
    AGENT_RUN_BINDING_FIELDS,
    AGENT_RUN_BINDING_SCHEMA_ID,
    AGENT_RUN_BINDING_SCHEMA_VERSION,
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_CONTEXTUAL_REQUEST_FIELDS,
    AGENT_RUN_DIRECT_COMMAND_AUTHORITY_MODE,
    AGENT_RUN_EXECUTION_PROFILE,
    AGENT_RUN_INITIATOR_FIELDS,
    AGENT_RUN_INITIATOR_SCHEMA_ID,
    AGENT_RUN_INITIATOR_SCHEMA_VERSION,
    AGENT_RUN_LOCAL_HTTP_COMMAND_ORIGIN,
    AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
    AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
    AGENT_RUN_MODEL_PROVIDER_ROLE,
    AGENT_RUN_PLUGIN_INITIATOR_KIND,
    AGENT_RUN_PROVIDER_RESULT_FIELDS,
    AGENT_RUN_PROVIDER_RESULT_SCHEMA_VERSION,
    AGENT_RUN_REQUEST_FIELDS,
    AGENT_RUN_REQUEST_SCHEMA_VERSION,
    AGENT_RUN_RESPONSE_FIELDS,
    AGENT_RUN_RESPONSE_SCHEMA_VERSION,
    AGENT_RUN_RISK_CLASS,
    AGENT_RUN_RUNTIME_REQUIREMENT_FIELDS,
    AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_ID,
    AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_VERSION,
    AGENT_RUN_SCOPED_GRANT_AUTHORITY_MODE,
    AgentRunContractValidationError,
    _canonical_digest,
    _json_object,
    _require_allowed_fields,
    _require_empty_object,
    _require_exact_fields,
    _require_fixed_text,
    _require_required_fields,
    _require_schema_version,
    _require_supported_single_move_execution_profile,
    _required_digest,
    _required_text,
    _validate_agent_provider_binding,
    _validate_model_provider_binding,
    _validate_text_blocks,
)
from branespace.kernel.domain.agents.runs.managed_execution import (
    MANAGED_AGENT_RUN_AUTHORITY_MODE,
    MANAGED_AGENT_RUN_INITIATOR_KIND,
    MANAGED_AGENT_RUN_INITIATOR_SCHEMA_ID,
    MANAGED_COMMAND_ORIGIN,
    ManagedAgentRunOrigin,
)
from branespace.kernel.domain.governance.remote_channels import (
    RemoteRouteBinding,
    require_remote_approval_context,
    text_commitment,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    DATA_EGRESS_CLASS_DELEGATED,
    PROVIDER_CLASS_COMPOSITE_MODEL,
    ModelInferenceAuthorityScope,
    ModelInferenceAuthorityValidationError,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    ContextualModelInferenceContractValidationError,
    ContextualModelInferenceRequest,
)
from branespace.kernel.domain.substrate.events import (
    EventValidationError,
    validate_payload,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like

REMOTE_AGENT_RUN_INITIATOR_SCHEMA_ID = "agent.run.remote_channel_initiator.v1"


@dataclass(frozen=True)
class AgentRunInitiator:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_agent_run_initiator_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunInitiator:
        return cls(payload)

    @classmethod
    def for_plugin(cls, caller_plugin_id: str) -> AgentRunInitiator:
        return cls(
            {
                "schema_id": AGENT_RUN_INITIATOR_SCHEMA_ID,
                "schema_version": AGENT_RUN_INITIATOR_SCHEMA_VERSION,
                "kind": AGENT_RUN_PLUGIN_INITIATOR_KIND,
                "actor_id": caller_plugin_id,
                "command_origin": AGENT_RUN_ALLOWED_COMMAND_ORIGIN,
                "authority_mode": AGENT_RUN_SCOPED_GRANT_AUTHORITY_MODE,
                "caller_plugin_id": caller_plugin_id,
            }
        )

    @classmethod
    def for_local_operator(cls, *, command_origin: str) -> AgentRunInitiator:
        return cls(
            {
                "schema_id": AGENT_RUN_INITIATOR_SCHEMA_ID,
                "schema_version": AGENT_RUN_INITIATOR_SCHEMA_VERSION,
                "kind": AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND,
                "actor_id": AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID,
                "command_origin": command_origin,
                "authority_mode": AGENT_RUN_DIRECT_COMMAND_AUTHORITY_MODE,
                "caller_plugin_id": None,
            }
        )

    @classmethod
    def for_remote_channel(cls, route: RemoteRouteBinding, *, turn_id: str) -> AgentRunInitiator:
        """Attribution only. The dedicated session owner must still prove live custody."""
        if type(route) is not RemoteRouteBinding:
            raise AgentRunContractValidationError("remote initiator route is invalid.")
        return cls(
            {
                "schema_id": REMOTE_AGENT_RUN_INITIATOR_SCHEMA_ID,
                "schema_version": 1,
                "kind": "remote_channel",
                "actor_id": route.actor_id,
                "command_origin": "remote.channel",
                "authority_mode": "paired_channel",
                "caller_plugin_id": None,
                "remote_channel": route.approval_context(turn_id),
            }
        )

    @classmethod
    def for_managed_origin(cls, origin: ManagedAgentRunOrigin) -> AgentRunInitiator:
        """Attribution only; the operation owner must prove live admission separately."""
        if type(origin) is not ManagedAgentRunOrigin:
            raise AgentRunContractValidationError("managed execution origin is invalid.")
        return cls(
            {
                "schema_id": MANAGED_AGENT_RUN_INITIATOR_SCHEMA_ID,
                "schema_version": 1,
                "kind": MANAGED_AGENT_RUN_INITIATOR_KIND,
                "actor_id": origin.principal_id,
                "command_origin": MANAGED_COMMAND_ORIGIN,
                "authority_mode": MANAGED_AGENT_RUN_AUTHORITY_MODE,
                "caller_plugin_id": None,
                "managed": origin.payload(),
            }
        )

    @property
    def kind(self) -> str:
        return self.payload["kind"]

    @property
    def actor_id(self) -> str:
        return self.payload["actor_id"]

    @property
    def command_origin(self) -> str:
        return self.payload["command_origin"]

    @property
    def authority_mode(self) -> str:
        return self.payload["authority_mode"]

    @property
    def caller_plugin_id(self) -> str | None:
        return self.payload["caller_plugin_id"]


@dataclass(frozen=True)
class AgentRunRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_agent_run_request_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunRequest:
        return cls(payload)

    @classmethod
    def from_sequential_payload(cls, payload: Any) -> AgentRunRequest:
        """Construct the exact request admitted by the sequential envelope."""

        from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
            validate_sequential_agent_run_request_payload,
        )

        instance = object.__new__(cls)
        object.__setattr__(
            instance,
            "payload",
            validate_sequential_agent_run_request_payload(payload),
        )
        return instance

    @property
    def text_goals(self) -> tuple[str, ...]:
        return tuple(block["text"] for block in self.payload["goal"])


@dataclass(frozen=True)
class AgentRunContextualRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_contextual_request_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunContextualRequest:
        return cls(payload)

    @property
    def text_goals(self) -> tuple[str, ...]:
        return tuple(block["text"] for block in self.payload["goal"])


@dataclass(frozen=True)
class AgentRunProviderResult:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_provider_result_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunProviderResult:
        return cls(payload)

    @property
    def text_outputs(self) -> tuple[str, ...]:
        return tuple(block["text"] for block in self.payload["output"])


@dataclass(frozen=True)
class AgentRunResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_agent_run_response_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunResponse:
        return cls(payload)

    @classmethod
    def from_result(
        cls,
        *,
        job_id: str,
        run_id: str,
        move_id: str,
        provider_result: AgentRunProviderResult,
    ) -> AgentRunResponse:
        if not isinstance(provider_result, AgentRunProviderResult):
            raise AgentRunContractValidationError(
                "provider_result must be an AgentRunProviderResult."
            )
        return cls(
            {
                "schema_version": AGENT_RUN_RESPONSE_SCHEMA_VERSION,
                "job_id": job_id,
                "run_id": run_id,
                "move_id": move_id,
                "output": provider_result.payload["output"],
            }
        )

    @property
    def text_outputs(self) -> tuple[str, ...]:
        return tuple(block["text"] for block in self.payload["output"])


@dataclass(frozen=True)
class AgentRunModelRequirementDescriptor:
    provider_id: str
    provider_plugin_id: str
    execution_profile: str = AGENT_RUN_EXECUTION_PROFILE
    required_model_role: str = AGENT_RUN_MODEL_PROVIDER_ROLE
    required_capability: str = MODEL_INFER_CAPABILITY_NAME
    accepted_bound_model_callback_attempts: int = AGENT_RUN_ACCEPTED_BOUND_MODEL_CALLBACK_ATTEMPTS
    schema_id: str = AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_ID
    schema_version: int = AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_VERSION
    _payload: Mapping[str, Any] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        payload = validate_agent_run_runtime_requirement_payload(
            {
                "schema_id": self.schema_id,
                "schema_version": self.schema_version,
                "provider_id": self.provider_id,
                "provider_plugin_id": self.provider_plugin_id,
                "execution_profile": self.execution_profile,
                "required_model_role": self.required_model_role,
                "required_capability": self.required_capability,
                "accepted_bound_model_callback_attempts": (
                    self.accepted_bound_model_callback_attempts
                ),
            }
        )
        object.__setattr__(self, "_payload", payload)

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunModelRequirementDescriptor:
        validated = validate_agent_run_runtime_requirement_payload(payload)
        return cls(
            provider_id=validated["provider_id"],
            provider_plugin_id=validated["provider_plugin_id"],
            execution_profile=validated["execution_profile"],
            required_model_role=validated["required_model_role"],
            required_capability=validated["required_capability"],
            accepted_bound_model_callback_attempts=validated[
                "accepted_bound_model_callback_attempts"
            ],
            schema_id=validated["schema_id"],
            schema_version=validated["schema_version"],
        )

    @property
    def payload(self) -> Mapping[str, Any]:
        return self._payload

    @property
    def digest(self) -> str:
        return agent_run_runtime_requirement_digest(self)


@dataclass(frozen=True)
class AgentRunBinding:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_agent_run_binding_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunBinding:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        agent_provider_id: str,
        agent_provider_plugin_id: str,
        agent_activated_manifest_digest: str,
        model_provider_id: str,
        model_provider_plugin_id: str,
        model_activated_manifest_digest: str,
        model_provider_class: str,
        model_data_egress_class: str,
        model_connection_type_id: str | None,
        selected_model_id: str,
        model_authority_scope_digest: str,
        runtime_requirement_digest: str,
        execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
    ) -> AgentRunBinding:
        return cls(
            {
                "schema_id": AGENT_RUN_BINDING_SCHEMA_ID,
                "schema_version": AGENT_RUN_BINDING_SCHEMA_VERSION,
                "execution_profile": execution_profile,
                "agent_provider": {
                    "role": AGENT_RUN_AGENT_PROVIDER_ROLE,
                    "provider_id": agent_provider_id,
                    "provider_plugin_id": agent_provider_plugin_id,
                    "capability_name": AGENT_RUN_CAPABILITY_NAME,
                    "risk_class": AGENT_RUN_RISK_CLASS,
                    "activated_manifest_digest": agent_activated_manifest_digest,
                },
                "model_provider": {
                    "role": AGENT_RUN_MODEL_PROVIDER_ROLE,
                    "provider_id": model_provider_id,
                    "provider_plugin_id": model_provider_plugin_id,
                    "capability_name": MODEL_INFER_CAPABILITY_NAME,
                    "risk_class": AGENT_RUN_RISK_CLASS,
                    "activated_manifest_digest": model_activated_manifest_digest,
                    "provider_class": model_provider_class,
                    "data_egress_class": model_data_egress_class,
                    "connection_type_id": model_connection_type_id,
                },
                "selected_model_id": selected_model_id,
                "model_authority_scope_digest": model_authority_scope_digest,
                "runtime_requirement_digest": runtime_requirement_digest,
            }
        )

    @property
    def digest(self) -> str:
        return agent_run_binding_digest(self)


@dataclass(frozen=True)
class AgentRunAuthorityScope:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_authority_scope_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunAuthorityScope:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        agent_provider_id: str,
        agent_provider_plugin_id: str,
        model_authority_scope: ModelInferenceAuthorityScope,
        binding: AgentRunBinding,
        execution_profile: str = AGENT_RUN_EXECUTION_PROFILE,
    ) -> AgentRunAuthorityScope:
        if not isinstance(model_authority_scope, ModelInferenceAuthorityScope):
            raise AgentRunContractValidationError(
                "model_authority_scope must be a ModelInferenceAuthorityScope."
            )
        if not isinstance(binding, AgentRunBinding):
            raise AgentRunContractValidationError("binding must be an AgentRunBinding.")
        _validate_authority_matches_binding(
            agent_provider_id=agent_provider_id,
            agent_provider_plugin_id=agent_provider_plugin_id,
            model_authority_scope=model_authority_scope,
            binding=binding,
        )
        if execution_profile != binding.payload["execution_profile"]:
            raise AgentRunContractValidationError(
                "agent authority execution profile does not match binding."
            )
        return cls(
            {
                "schema_version": AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_VERSION,
                "agent_provider": {
                    "provider_id": agent_provider_id,
                    "provider_plugin_id": agent_provider_plugin_id,
                    "provider_class": AGENT_RUN_AGENT_PROVIDER_CLASS,
                    "direct_egress_class": AGENT_RUN_AGENT_DIRECT_EGRESS_CLASS,
                },
                "execution_profile": execution_profile,
                "model_authority_scope": model_authority_scope.payload,
                "binding_digest": binding.digest,
            }
        )

    @property
    def schema_id(self) -> str:
        return AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_ID

    @property
    def digest(self) -> str:
        return agent_run_authority_scope_digest(self)


def validate_agent_run_initiator_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "agent run initiator")
    remote = contract_payload.get("schema_id") == REMOTE_AGENT_RUN_INITIATOR_SCHEMA_ID
    managed = contract_payload.get("schema_id") == MANAGED_AGENT_RUN_INITIATOR_SCHEMA_ID
    extra = {"managed"} if managed else {"remote_channel"} if remote else set()
    _require_exact_fields(
        contract_payload,
        AGENT_RUN_INITIATOR_FIELDS | extra,
        "agent run initiator",
    )
    _require_fixed_text(
        "schema_id",
        contract_payload["schema_id"],
        MANAGED_AGENT_RUN_INITIATOR_SCHEMA_ID
        if managed
        else REMOTE_AGENT_RUN_INITIATOR_SCHEMA_ID
        if remote
        else AGENT_RUN_INITIATOR_SCHEMA_ID,
    )
    _require_schema_version(
        contract_payload["schema_version"],
        AGENT_RUN_INITIATOR_SCHEMA_VERSION,
        "agent run initiator",
    )
    kind = _required_text("kind", contract_payload["kind"])
    actor_id = _required_text("actor_id", contract_payload["actor_id"])
    command_origin = _required_text("command_origin", contract_payload["command_origin"])
    authority_mode = _required_text("authority_mode", contract_payload["authority_mode"])
    caller_plugin_id = contract_payload["caller_plugin_id"]

    if managed:
        origin = ManagedAgentRunOrigin.from_payload(contract_payload["managed"])
        if (
            kind != MANAGED_AGENT_RUN_INITIATOR_KIND
            or caller_plugin_id is not None
            or command_origin != MANAGED_COMMAND_ORIGIN
            or authority_mode != MANAGED_AGENT_RUN_AUTHORITY_MODE
            or actor_id != origin.principal_id
        ):
            raise AgentRunContractValidationError("managed initiator fields are invalid.")
    elif remote:
        try:
            require_remote_approval_context(contract_payload["remote_channel"])
        except ValueError:
            raise AgentRunContractValidationError("remote initiator context is invalid.") from None
        if (
            kind != "remote_channel"
            or caller_plugin_id is not None
            or command_origin != "remote.channel"
            or authority_mode != "paired_channel"
            or actor_id
            != "remote.channel:"
            + text_commitment(
                contract_payload["remote_channel"]["route_id"],
            )[7:]
        ):
            raise AgentRunContractValidationError("remote initiator fields are invalid.")
    elif kind == AGENT_RUN_PLUGIN_INITIATOR_KIND:
        if (
            not isinstance(caller_plugin_id, str)
            or caller_plugin_id != actor_id
            or command_origin != AGENT_RUN_ALLOWED_COMMAND_ORIGIN
            or authority_mode != AGENT_RUN_SCOPED_GRANT_AUTHORITY_MODE
        ):
            raise AgentRunContractValidationError("plugin initiator fields are invalid.")
        _required_text("caller_plugin_id", caller_plugin_id)
    elif kind == AGENT_RUN_LOCAL_OPERATOR_INITIATOR_KIND:
        if (
            caller_plugin_id is not None
            or actor_id != AGENT_RUN_LOCAL_OPERATOR_ACTOR_ID
            or command_origin
            not in {AGENT_RUN_ALLOWED_COMMAND_ORIGIN, AGENT_RUN_LOCAL_HTTP_COMMAND_ORIGIN}
            or authority_mode != AGENT_RUN_DIRECT_COMMAND_AUTHORITY_MODE
        ):
            raise AgentRunContractValidationError("local operator initiator fields are invalid.")
    else:
        raise AgentRunContractValidationError("agent run initiator kind is unsupported.")

    try:
        validate_payload(contract_payload)
    except EventValidationError as exc:
        raise AgentRunContractValidationError("agent run initiator is invalid.") from exc
    return freeze_json_like(contract_payload)


def validate_agent_run_request_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "agent run request")
    _require_allowed_fields(contract_payload, AGENT_RUN_REQUEST_FIELDS, "agent run request")
    _require_required_fields(
        contract_payload,
        frozenset(("schema_version", "goal")),
        "agent run request",
    )
    _require_schema_version(
        contract_payload["schema_version"],
        AGENT_RUN_REQUEST_SCHEMA_VERSION,
        "agent run request",
    )
    _validate_text_blocks(contract_payload["goal"], "agent run goal")
    if "metadata" in contract_payload:
        _require_empty_object(contract_payload["metadata"], "agent run metadata")
    return freeze_json_like(contract_payload)


def validate_agent_run_contextual_request_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "contextual agent run request")
    _require_exact_fields(
        contract_payload,
        AGENT_RUN_CONTEXTUAL_REQUEST_FIELDS,
        "contextual agent run request",
    )
    _require_schema_version(
        contract_payload["schema_version"],
        AGENT_RUN_REQUEST_SCHEMA_VERSION,
        "contextual agent run request",
    )
    _validate_text_blocks(contract_payload["goal"], "contextual agent run goal")
    try:
        contextual = ContextualModelInferenceRequest.from_payload(
            {
                "schema_version": 1,
                "input": list(contract_payload["goal"]) + list(contract_payload["attachments"]),
                "generation": {},
                "metadata": {},
            }
        )
    except ContextualModelInferenceContractValidationError as exc:
        raise AgentRunContractValidationError(
            "contextual agent run attachments are invalid."
        ) from exc
    if len(contextual.artifact_inputs) != len(contract_payload["attachments"]):
        raise AgentRunContractValidationError("contextual agent run attachments are invalid.")
    _require_empty_object(contract_payload["metadata"], "contextual agent run metadata")
    return freeze_json_like(contract_payload)


def validate_agent_run_provider_result_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "agent run provider result")
    _require_exact_fields(
        contract_payload,
        AGENT_RUN_PROVIDER_RESULT_FIELDS,
        "agent run provider result",
    )
    _require_schema_version(
        contract_payload["schema_version"],
        AGENT_RUN_PROVIDER_RESULT_SCHEMA_VERSION,
        "agent run provider result",
    )
    _validate_text_blocks(contract_payload["output"], "agent run provider output")
    return freeze_json_like(contract_payload)


def validate_agent_run_response_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "agent run response")
    _require_exact_fields(contract_payload, AGENT_RUN_RESPONSE_FIELDS, "agent run response")
    _require_schema_version(
        contract_payload["schema_version"],
        AGENT_RUN_RESPONSE_SCHEMA_VERSION,
        "agent run response",
    )
    for field_name in ("job_id", "run_id", "move_id"):
        _required_text(field_name, contract_payload[field_name])
    _validate_text_blocks(contract_payload["output"], "agent run response output")
    return freeze_json_like(contract_payload)


def validate_agent_run_runtime_requirement_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "agent run runtime requirement")
    _require_exact_fields(
        contract_payload,
        AGENT_RUN_RUNTIME_REQUIREMENT_FIELDS,
        "agent run runtime requirement",
    )
    _require_fixed_text(
        "schema_id",
        contract_payload["schema_id"],
        AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_ID,
    )
    _require_schema_version(
        contract_payload["schema_version"],
        AGENT_RUN_RUNTIME_REQUIREMENT_SCHEMA_VERSION,
        "agent run runtime requirement",
    )
    _required_text("provider_id", contract_payload["provider_id"])
    _required_text("provider_plugin_id", contract_payload["provider_plugin_id"])
    _require_supported_single_move_execution_profile(contract_payload["execution_profile"])
    _require_fixed_text(
        "required_model_role",
        contract_payload["required_model_role"],
        AGENT_RUN_MODEL_PROVIDER_ROLE,
    )
    _require_fixed_text(
        "required_capability",
        contract_payload["required_capability"],
        MODEL_INFER_CAPABILITY_NAME,
    )
    attempts = contract_payload["accepted_bound_model_callback_attempts"]
    if type(attempts) is not int or attempts != AGENT_RUN_ACCEPTED_BOUND_MODEL_CALLBACK_ATTEMPTS:
        raise AgentRunContractValidationError(
            "accepted_bound_model_callback_attempts must be exactly integer 1."
        )
    return freeze_json_like(contract_payload)


def agent_run_runtime_requirement_digest(
    requirement: AgentRunModelRequirementDescriptor,
) -> str:
    if not isinstance(requirement, AgentRunModelRequirementDescriptor):
        raise AgentRunContractValidationError(
            "requirement must be an AgentRunModelRequirementDescriptor."
        )
    return _canonical_digest(requirement.payload)


def validate_agent_run_binding_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "agent run binding")
    _require_exact_fields(contract_payload, AGENT_RUN_BINDING_FIELDS, "agent run binding")
    _require_fixed_text(
        "schema_id",
        contract_payload["schema_id"],
        AGENT_RUN_BINDING_SCHEMA_ID,
    )
    _require_schema_version(
        contract_payload["schema_version"],
        AGENT_RUN_BINDING_SCHEMA_VERSION,
        "agent run binding",
    )
    _require_supported_single_move_execution_profile(contract_payload["execution_profile"])
    agent_provider = _validate_agent_provider_binding(contract_payload["agent_provider"])
    model_provider = _validate_model_provider_binding(contract_payload["model_provider"])
    selected_model_id = _required_text(
        "selected_model_id",
        contract_payload["selected_model_id"],
    )
    model_scope_digest = _required_digest(
        "model_authority_scope_digest",
        contract_payload["model_authority_scope_digest"],
    )
    _required_digest(
        "runtime_requirement_digest",
        contract_payload["runtime_requirement_digest"],
    )
    if agent_provider["provider_plugin_id"] == model_provider["provider_plugin_id"]:
        raise AgentRunContractValidationError(
            "agent and model providers must be owned by different plugins."
        )
    if (
        model_provider["provider_class"] == PROVIDER_CLASS_COMPOSITE_MODEL
        or model_provider["data_egress_class"] == DATA_EGRESS_CLASS_DELEGATED
    ):
        raise AgentRunContractValidationError("bound model provider must be terminal.")

    try:
        derived_model_scope = ModelInferenceAuthorityScope.from_parts(
            provider_id=model_provider["provider_id"],
            provider_plugin_id=model_provider["provider_plugin_id"],
            provider_class=model_provider["provider_class"],
            model_id=selected_model_id,
            data_egress_class=model_provider["data_egress_class"],
            connection_type_id=model_provider["connection_type_id"],
        )
    except ModelInferenceAuthorityValidationError as exc:
        raise AgentRunContractValidationError(
            "binding model authority metadata is invalid."
        ) from exc
    if derived_model_scope.digest != model_scope_digest:
        raise AgentRunContractValidationError(
            "model_authority_scope_digest does not match binding model metadata."
        )
    return freeze_json_like(contract_payload)


def agent_run_binding_digest(binding: AgentRunBinding) -> str:
    if not isinstance(binding, AgentRunBinding):
        raise AgentRunContractValidationError("binding must be an AgentRunBinding.")
    return _canonical_digest(binding.payload)


def validate_agent_run_authority_scope_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "agent run authority scope")
    _require_exact_fields(
        contract_payload,
        AGENT_RUN_AUTHORITY_SCOPE_FIELDS,
        "agent run authority scope",
    )
    _require_schema_version(
        contract_payload["schema_version"],
        AGENT_RUN_AUTHORITY_SCOPE_SCHEMA_VERSION,
        "agent run authority scope",
    )
    agent_provider = _json_object(
        contract_payload["agent_provider"],
        "agent run authority agent_provider",
    )
    _require_exact_fields(
        agent_provider,
        _AGENT_PROVIDER_AUTHORITY_FIELDS,
        "agent run authority agent_provider",
    )
    _required_text("provider_id", agent_provider["provider_id"])
    _required_text("provider_plugin_id", agent_provider["provider_plugin_id"])
    _require_fixed_text(
        "provider_class",
        agent_provider["provider_class"],
        AGENT_RUN_AGENT_PROVIDER_CLASS,
    )
    _require_fixed_text(
        "direct_egress_class",
        agent_provider["direct_egress_class"],
        AGENT_RUN_AGENT_DIRECT_EGRESS_CLASS,
    )
    _require_supported_single_move_execution_profile(contract_payload["execution_profile"])
    try:
        ModelInferenceAuthorityScope.from_payload(contract_payload["model_authority_scope"])
    except ModelInferenceAuthorityValidationError as exc:
        raise AgentRunContractValidationError(
            "model_authority_scope must be a valid model inference authority scope."
        ) from exc
    _required_digest("binding_digest", contract_payload["binding_digest"])
    return freeze_json_like(contract_payload)


def agent_run_authority_scope_digest(scope: AgentRunAuthorityScope) -> str:
    if not isinstance(scope, AgentRunAuthorityScope):
        raise AgentRunContractValidationError("scope must be an AgentRunAuthorityScope.")
    return _canonical_digest(scope.payload)


def _validate_authority_matches_binding(
    *,
    agent_provider_id: str,
    agent_provider_plugin_id: str,
    model_authority_scope: ModelInferenceAuthorityScope,
    binding: AgentRunBinding,
) -> None:
    agent_binding = binding.payload["agent_provider"]
    model_binding = binding.payload["model_provider"]
    model_scope = model_authority_scope.payload
    if (
        agent_provider_id != agent_binding["provider_id"]
        or agent_provider_plugin_id != agent_binding["provider_plugin_id"]
    ):
        raise AgentRunContractValidationError("agent authority does not match binding.")
    if (
        model_scope["provider"]["provider_id"] != model_binding["provider_id"]
        or model_scope["provider"]["provider_plugin_id"] != model_binding["provider_plugin_id"]
        or model_scope["provider"]["provider_class"] != model_binding["provider_class"]
        or model_scope["model"]["model_id"] != binding.payload["selected_model_id"]
        or model_scope["data_egress"]["class"] != model_binding["data_egress_class"]
        or model_scope["connection"]["connection_type_id"] != model_binding["connection_type_id"]
        or model_authority_scope.digest != binding.payload["model_authority_scope_digest"]
    ):
        raise AgentRunContractValidationError("model authority does not match binding.")
