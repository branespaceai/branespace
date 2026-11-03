"""Content-free contracts and durable payloads for the sequential model callback."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from uuid import RFC_4122, UUID

from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveCallbackResult,
)
from branespace.app.services.models.inference.bound_invocations import (
    _PresealedModelInferenceChild,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    validate_agent_run_initiator_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE as SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contracts import (
    AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE,
    AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
    AgentRunSequentialModelInferenceIntent,
    AgentRunSequentialModelInputSelection,
    AgentRunSequentialMoveMetadata,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_CONTRACT_SEQUENTIAL_EXECUTION_PROFILES,
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SUPPORTED_SEQUENTIAL_EXECUTION_PROFILES,
    agent_run_sequential_execution_profile_is_contextual,
)
from branespace.kernel.domain.extensions.runtime import Move, MoveState
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_inference_tools import (
    MODEL_INFER_CONTEXTUAL_TOOLS_REQUEST_SCHEMA_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_REQUEST_SCHEMA_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_REQUEST_SCHEMA_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V4_REQUEST_SCHEMA_ID,
    MODEL_INFER_TOOLS_REQUEST_SCHEMA_ID,
    MODEL_INFER_TOOLS_RESPONSE_SCHEMA_ID,
    MODEL_INFER_UNIFIED_TOOLS_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.substrate.branes import Relation, RelationParticipant
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.ports.substrate.transactions import TransactionScope

SEQUENTIAL_MODEL_CALLBACK_UNAVAILABLE_REASON = "sequential agent model callback is unavailable."

_SIGNED_64_MAX = (1 << 63) - 1
_SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$", re.ASCII)


class SequentialAgentModelCallbackUnavailable(RuntimeError):
    """A sanitized known callback failure; provider detail never crosses this seam."""

    def __init__(self, reason_code: str) -> None:
        if reason_code not in {
            "cancelled",
            "authority_denied",
            "binding_changed",
            "unavailable",
            "provider_failed",
            "response_invalid",
        }:
            raise ValueError("sequential model callback reason is invalid.")
        super().__init__(SEQUENTIAL_MODEL_CALLBACK_UNAVAILABLE_REASON)
        self.reason_code = reason_code


@dataclass(frozen=True, slots=True, repr=False)
class SequentialAgentModelCallbackIdentity:
    """Content-free identity copied from one exact initialized Run session."""

    invocation_id: str
    job_id: str
    run_id: str
    initiator: Mapping[str, Any] = field(repr=False)
    agent_provider_id: str
    agent_provider_plugin_id: str
    binding_digest: str
    authority_scope_schema_id: str
    authority_scope_digest: str
    delegation_id: str
    delegation_scope_digest: str
    delegation_revision_at_admission: int
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str
    model_authority_scope_schema_id: str
    model_authority_scope_digest: str
    memory_mode: str
    worker_generation_id: str
    execution_profile: str = AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE

    def __post_init__(self) -> None:
        for field_name in (
            "invocation_id",
            "job_id",
            "run_id",
            "delegation_id",
            "worker_generation_id",
        ):
            _require_uuid(field_name, getattr(self, field_name))
        for field_name in (
            "agent_provider_id",
            "agent_provider_plugin_id",
            "authority_scope_schema_id",
            "model_provider_id",
            "model_provider_plugin_id",
            "model_id",
            "model_authority_scope_schema_id",
        ):
            _require_text(field_name, getattr(self, field_name))
        for field_name in (
            "binding_digest",
            "authority_scope_digest",
            "delegation_scope_digest",
            "model_authority_scope_digest",
        ):
            _require_digest(field_name, getattr(self, field_name))
        if (
            type(self.delegation_revision_at_admission) is not int
            or self.delegation_revision_at_admission < 1
            or self.delegation_revision_at_admission > _SIGNED_64_MAX
        ):
            raise ValueError("delegation_revision_at_admission is invalid.")
        if self.memory_mode not in {"disabled", "bound"}:
            raise ValueError("memory_mode must be disabled or bound.")
        if self.execution_profile not in AGENT_RUN_CONTRACT_SEQUENTIAL_EXECUTION_PROFILES:
            raise ValueError("execution_profile is not a supported sequential profile.")
        if self.model_provider_plugin_id == self.agent_provider_plugin_id:
            raise ValueError("the bound leaf model must be owned by another plugin.")
        initiator = validate_agent_run_initiator_payload(self.initiator)
        from branespace.kernel.domain.tools.agent.authority.scopes import (
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
            FUNCTION_TOOLS_PROFILE,
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
        )

        remote = initiator["kind"] == "remote_channel"
        if remote and self.execution_profile not in {
            FUNCTION_TOOLS_PROFILE,
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
            UNIFIED_FUNCTION_TOOLS_PROFILE,
        }:
            raise ValueError("remote initiator requires the function-tool Run owner.")
        if not remote and (
            initiator["kind"] != "local_operator"
            or initiator["actor_id"] != "local.node.operator"
            or initiator["authority_mode"] != "direct_command"
            or initiator["caller_plugin_id"] is not None
            or initiator["command_origin"] not in {"local.cli", "local.http"}
        ):
            raise ValueError("initiator is not an exact direct local operator.")
        object.__setattr__(self, "initiator", initiator)

    @property
    def command_origin(self) -> str:
        return self.initiator["command_origin"]


@dataclass(frozen=True, slots=True)
class SequentialAgentModelLayoutReference:
    """Content-free lineage for one resolved opaque worker handle."""

    kind: str
    handle_ordinal: int

    def __post_init__(self) -> None:
        if self.kind not in {"base", "memory", "transient", "history"}:
            raise ValueError("model layout kind is invalid.")
        if (
            type(self.handle_ordinal) is not int
            or self.handle_ordinal < 0
            or self.handle_ordinal > _SIGNED_64_MAX
        ):
            raise ValueError("model layout handle_ordinal is invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class SequentialAgentResolvedModelLayout:
    """Process-local handle resolution; text is deliberately redacted from repr."""

    references: tuple[SequentialAgentModelLayoutReference, ...]
    text_inputs: tuple[str, ...] = field(repr=False)
    memory_recall_move: Move | None = field(default=None, repr=False)
    text_composition: str | None = None
    instruction_references: tuple[SequentialAgentModelLayoutReference, ...] = ()
    instruction_texts: tuple[str, ...] = field(default=(), repr=False)
    settled_results: tuple[tuple[int, str], ...] = field(default=(), repr=False)

    def __post_init__(self) -> None:
        if self.text_composition is not None and (
            type(self.text_composition) is not str or self.text_composition != "ordered_text.v1"
        ):
            raise ValueError("resolved model layout composition is invalid.")
        if type(self.references) is not tuple or not self.references:
            raise ValueError("resolved model layout must be a non-empty tuple.")
        if any(type(item) is not SequentialAgentModelLayoutReference for item in self.references):
            raise TypeError("resolved model layout references are invalid.")
        if len(set(self.references)) != len(self.references):
            raise ValueError("resolved model layout repeats a handle.")
        if (
            type(self.instruction_references) is not tuple
            or type(self.instruction_texts) is not tuple
            or len(self.instruction_references) != len(self.instruction_texts)
            or any(
                type(item) is not SequentialAgentModelLayoutReference or item.kind != "transient"
                for item in self.instruction_references
            )
            or any(type(text) is not str or not text for text in self.instruction_texts)
            or len(set(self.instruction_references)) != len(self.instruction_references)
            or set(self.instruction_references).intersection(self.references)
            or (self.instruction_references and self.text_composition != "ordered_text.v1")
        ):
            raise ValueError("resolved model instruction selection is invalid.")
        if (
            type(self.text_inputs) is not tuple
            or len(self.text_inputs) != len(self.references)
            or any(type(text) is not str or not text for text in self.text_inputs)
        ):
            raise ValueError("resolved model layout text is invalid.")
        memory_present = any(item.kind == "memory" for item in self.references)
        if memory_present:
            if (
                type(self.memory_recall_move) is not Move
                or self.memory_recall_move.move_type != "agent.run.memory_recall.v1"
                or self.memory_recall_move.state is not MoveState.COMPLETED
            ):
                raise ValueError("Memory layout requires its canonical completed Recall Move.")
        elif self.memory_recall_move is not None:
            raise ValueError("a non-Memory layout cannot carry a Recall Move.")


@dataclass(frozen=True, slots=True, repr=False)
class SequentialBoundModelEffectCustody:
    """Exact presealed leaf evidence and effect-only host resources."""

    app_home: Path
    plugin_source_roots: tuple[Path, ...]
    child: _PresealedModelInferenceChild = field(repr=False)
    artifact_inputs: tuple[Mapping[str, Any], ...] = field(default=(), repr=False)
    vault: SecretVault | None = field(default=None, repr=False, compare=False)
    conversation_source: object | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.app_home, Path):
            raise TypeError("app_home must be a Path.")
        if type(self.plugin_source_roots) is not tuple or any(
            not isinstance(root, Path) for root in self.plugin_source_roots
        ):
            raise TypeError("plugin_source_roots must be a tuple of Paths.")
        if type(self.child) is not _PresealedModelInferenceChild:
            raise TypeError("child must be exact presealed model evidence.")
        if type(self.artifact_inputs) is not tuple:
            raise TypeError("artifact_inputs must be a tuple.")
        self.child.__post_init__()
        contextual = (
            self.child.provider_contract.contract_id,
            self.child.provider_contract.contract_digest,
        ) == (MODEL_INFER_CONTEXTUAL_CONTRACT_ID, MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST)
        if contextual != bool(self.artifact_inputs):
            raise ValueError("model custody artifacts do not match its exact contract.")


class SequentialBoundModelSessionCustody(Protocol):
    """Process-local worker/session fence; never reconstructed from durable ids."""

    def require_callback_delegation_revision(
        self,
        *,
        run_id: str,
        delegation_id: str,
        delegation_scope_digest: str,
        binding_digest: str,
        worker_generation_id: str,
        storage_phase=None,
    ) -> int: ...

    def model_effect_currentness(
        self,
        *,
        run_id: str,
        move_id: str,
        callback_ordinal: int,
        binding_digest: str,
        worker_generation_id: str,
        storage_phase=None,
    ) -> str | None: ...


class SequentialAgentModelFactsLedger(Protocol):
    """Narrow in-transaction writer and strict readback seam."""

    def require_active(self, scope: TransactionScope) -> None: ...

    def append(
        self,
        *,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: Mapping[str, Any],
    ) -> Event: ...

    def get_event(self, event_id: str) -> Event | None: ...

    def list_events_by_type(
        self,
        *,
        event_types: tuple[str, ...],
        limit: int,
        move_id: str | None = None,
        invocation_id: str | None = None,
    ) -> tuple[Event, ...]: ...

    def create_relation_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        relation_type: str,
        participants: Sequence[RelationParticipant],
        actor_id: str | None,
        weight: float = 1.0,
        schema_version: int = 1,
    ) -> Relation: ...

    def get_relation(self, relation_id: str) -> Relation | None: ...

    def list_relations_for_target_by_types(
        self,
        *,
        target_type: str,
        target_id: str,
        relation_types: Sequence[str],
        limit: int,
    ) -> tuple[Relation, ...]: ...


class SequentialAgentModelMoveLifecycle(Protocol):
    """The exact role-specific entrypoint supplied by the lifecycle owner."""

    def invoke_model_move[ValueT](
        self,
        *,
        move_metadata: Mapping[str, Any],
        facts: object,
        execute_effect: object,
    ) -> SequentialMoveCallbackResult[ValueT]: ...


def model_move_metadata(identity: SequentialAgentModelCallbackIdentity) -> Mapping[str, Any]:
    return AgentRunSequentialMoveMetadata(
        {
            "schema_id": "agent.run.sequential.move_metadata.v1",
            "schema_version": AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
            "invocation_id": identity.invocation_id,
            "agent_provider_id": identity.agent_provider_id,
            "agent_provider_plugin_id": identity.agent_provider_plugin_id,
            "execution_profile": identity.execution_profile,
            "binding_digest": identity.binding_digest,
            "authority_scope_schema_id": identity.authority_scope_schema_id,
            "authority_scope_digest": identity.authority_scope_digest,
            "delegation_id": identity.delegation_id,
            "delegation_scope_digest": identity.delegation_scope_digest,
            "delegation_revision_at_admission": identity.delegation_revision_at_admission,
            "move_role": "model_inference",
            "role_binding_digest": identity.binding_digest,
            "model_provider_id": identity.model_provider_id,
            "model_provider_plugin_id": identity.model_provider_plugin_id,
            "model_id": identity.model_id,
            "model_authority_scope_digest": identity.model_authority_scope_digest,
            "payload_persisted": False,
            "response_data_persisted": False,
        }
    ).payload


def model_input_selection_payload(
    *,
    identity: SequentialAgentModelCallbackIdentity,
    move: Move,
    layout: SequentialAgentResolvedModelLayout,
) -> Mapping[str, Any]:
    return AgentRunSequentialModelInputSelection({
        **model_input_selection_fields(identity=identity, layout=layout), "move_id": move.id,
    }).payload


def model_input_selection_fields(
    *,
    identity: SequentialAgentModelCallbackIdentity,
    layout: SequentialAgentResolvedModelLayout,
) -> Mapping[str, Any]:
    version = 3 if layout.instruction_references else 2 if layout.text_composition else 1
    return {
        "schema_id": f"agent.run.sequential.model_input_selection.v{version}",
        "schema_version": version,
        **(
            {
                "instruction_entries": [
                    {
                        "position": position,
                        "kind": reference.kind,
                        "handle_ordinal": reference.handle_ordinal,
                    }
                    for position, reference in enumerate(layout.instruction_references, start=1)
                ]
            }
            if version == 3
            else {}
        ),
        **(
            {"text_composition": layout.text_composition}
            if layout.text_composition is not None
            else {}
        ),
        "invocation_id": identity.invocation_id,
        "job_id": identity.job_id,
        "run_id": identity.run_id,
        "agent_provider_id": identity.agent_provider_id,
        "agent_provider_plugin_id": identity.agent_provider_plugin_id,
        "execution_profile": identity.execution_profile,
        "binding_digest": identity.binding_digest,
        "authority_scope_digest": identity.authority_scope_digest,
        "memory_mode": identity.memory_mode,
        "memory_recall_move_id": (
            None if layout.memory_recall_move is None else layout.memory_recall_move.id
        ),
        "layout_entries": [
            {
                "position": position,
                "kind": reference.kind,
                "handle_ordinal": reference.handle_ordinal,
            }
            for position, reference in enumerate(layout.references, start=1)
        ],
        "payload_persisted": False,
        "response_data_persisted": False,
    }


def model_inference_intent_payload(
    *,
    identity: SequentialAgentModelCallbackIdentity,
    move: Move,
    child_model_invocation_id: str,
    selection_event_id: str,
) -> Mapping[str, Any]:
    return AgentRunSequentialModelInferenceIntent({
        **model_inference_intent_fields(
            identity=identity, child_model_invocation_id=child_model_invocation_id,
        ),
        "move_id": move.id, "model_input_selection_event_id": selection_event_id,
    }).payload


def model_inference_intent_fields(
    *,
    identity: SequentialAgentModelCallbackIdentity,
    child_model_invocation_id: str,
) -> Mapping[str, Any]:
    contextual = agent_run_sequential_execution_profile_is_contextual(identity.execution_profile)
    function_tools = identity.execution_profile in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
    request_schema = (
        {
            FUNCTION_TOOLS_PROFILE: MODEL_INFER_TOOLS_REQUEST_SCHEMA_ID,
            CONTEXTUAL_FUNCTION_TOOLS_PROFILE: MODEL_INFER_CONTEXTUAL_TOOLS_REQUEST_SCHEMA_ID,
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE: MODEL_INFER_CONTEXTUAL_TOOLS_V2_REQUEST_SCHEMA_ID,
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE: MODEL_INFER_CONTEXTUAL_TOOLS_V3_REQUEST_SCHEMA_ID,
            UNIFIED_FUNCTION_TOOLS_PROFILE: MODEL_INFER_CONTEXTUAL_TOOLS_V4_REQUEST_SCHEMA_ID,
        }[identity.execution_profile]
        if function_tools
        else (
            MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID
            if contextual
            else MODEL_INFER_REQUEST_SCHEMA_ID
        )
    )
    return {
        "schema_id": "agent.run.sequential.model_inference_intent.v1",
        "schema_version": AGENT_RUN_SEQUENTIAL_SCHEMA_VERSION,
        "invocation_id": identity.invocation_id,
        "child_model_invocation_id": child_model_invocation_id,
        "job_id": identity.job_id,
        "run_id": identity.run_id,
        "initiator": identity.initiator,
        "agent_provider_id": identity.agent_provider_id,
        "agent_provider_plugin_id": identity.agent_provider_plugin_id,
        "model_provider_id": identity.model_provider_id,
        "model_provider_plugin_id": identity.model_provider_plugin_id,
        "model_id": identity.model_id,
        "execution_profile": identity.execution_profile,
        "binding_digest": identity.binding_digest,
        "authority_scope_schema_id": identity.authority_scope_schema_id,
        "authority_scope_digest": identity.authority_scope_digest,
        "model_authority_scope_schema_id": identity.model_authority_scope_schema_id,
        "model_authority_scope_digest": identity.model_authority_scope_digest,
        "request_schema_id": request_schema,
        "response_schema_id": (
            MODEL_INFER_UNIFIED_TOOLS_RESPONSE_SCHEMA_ID
            if identity.execution_profile == UNIFIED_FUNCTION_TOOLS_PROFILE
            else MODEL_INFER_TOOLS_RESPONSE_SCHEMA_ID
            if function_tools
            else MODEL_INFER_RESPONSE_SCHEMA_ID
        ),
        "payload_persisted": False,
        "response_data_persisted": False,
    }


def require_child_matches_identity(
    child: _PresealedModelInferenceChild,
    identity: SequentialAgentModelCallbackIdentity,
) -> None:
    scope = child.authority_scope.payload
    if (
        identity.execution_profile not in AGENT_RUN_SUPPORTED_SEQUENTIAL_EXECUTION_PROFILES
        or child.caller_activation.plugin_id != identity.agent_provider_plugin_id
        or child.provider.provider_id != identity.model_provider_id
        or child.provider.provider_plugin_id != identity.model_provider_plugin_id
        or child.authority_scope.schema_id != identity.model_authority_scope_schema_id
        or child.authority_scope.digest != identity.model_authority_scope_digest
        or scope["model"]["model_id"] != identity.model_id
        or (
            child.provider_contract.contract_id,
            child.provider_contract.contract_digest,
        )
        != (
            (MODEL_INFER_CONTEXTUAL_CONTRACT_ID, MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST)
            if agent_run_sequential_execution_profile_is_contextual(identity.execution_profile)
            else (MODEL_INFER_CONTRACT_ID, MODEL_INFER_CONTRACT_DIGEST)
        )
    ):
        raise ValueError("presealed leaf model evidence does not match the Run binding.")


def validate_layout_for_identity(
    layout: SequentialAgentResolvedModelLayout,
    identity: SequentialAgentModelCallbackIdentity,
) -> SequentialAgentResolvedModelLayout:
    if type(layout) is not SequentialAgentResolvedModelLayout:
        raise TypeError("layout must be an exact resolved model layout.")
    if bool(layout.instruction_references) != (
        identity.execution_profile
        in {INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE, UNIFIED_FUNCTION_TOOLS_PROFILE}
    ):
        raise SequentialAgentModelCallbackUnavailable("unavailable")
    if (
        layout.text_composition is not None
        and identity.execution_profile not in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
    ):
        raise SequentialAgentModelCallbackUnavailable("unavailable")
    memory_present = any(item.kind == "memory" for item in layout.references)
    if identity.memory_mode == "disabled" and memory_present:
        raise SequentialAgentModelCallbackUnavailable("unavailable")
    if (
        layout.memory_recall_move is not None
        and layout.memory_recall_move.run_id != identity.run_id
    ):
        raise SequentialAgentModelCallbackUnavailable("unavailable")
    return layout


def validate_generation(value: Mapping[str, Any]) -> Mapping[str, Any]:
    if type(value) is not dict or set(value) not in (set(), {"max_output_tokens"}):
        raise SequentialAgentModelCallbackUnavailable("unavailable")
    if "max_output_tokens" in value and (
        type(value["max_output_tokens"]) is not int
        or value["max_output_tokens"] < 1
        or value["max_output_tokens"] > _SIGNED_64_MAX
    ):
        raise SequentialAgentModelCallbackUnavailable("unavailable")
    return freeze_json_like(value)


def require_running_model_move(
    move: Move,
    *,
    identity: SequentialAgentModelCallbackIdentity,
    callback_ordinal: int,
) -> None:
    if (
        type(move) is not Move
        or move.run_id != identity.run_id
        or move.sequence != callback_ordinal
        or move.move_type != AGENT_RUN_SEQUENTIAL_MODEL_INFERENCE_MOVE_TYPE
        or move.state is not MoveState.RUNNING
        or move.payload != model_move_metadata(identity)
    ):
        raise ValueError("running model Move does not match exact callback custody.")


def _require_uuid(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise ValueError(f"{field_name} must be a canonical UUID.")
    try:
        parsed = UUID(value)
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be a canonical UUID.") from exc
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise ValueError(f"{field_name} must be a canonical RFC-4122 UUID.")
    return value


def _require_text(field_name: str, value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError(f"{field_name} must be non-empty unpadded text.")
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise ValueError(f"{field_name} must contain Unicode scalar values.")
    if len(value.encode("utf-8")) > 255:
        raise ValueError(f"{field_name} exceeds the identifier limit.")
    return value


def _require_digest(field_name: str, value: object) -> str:
    if type(value) is not str or _SHA256_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} must be a canonical sha256 digest.")
    return value


__all__ = [
    "AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE",
    "SEQUENTIAL_MODEL_CALLBACK_UNAVAILABLE_REASON",
    "SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE",
    "SequentialAgentModelCallbackIdentity",
    "SequentialAgentModelCallbackUnavailable",
    "SequentialAgentModelFactsLedger",
    "SequentialAgentModelLayoutReference",
    "SequentialAgentModelMoveLifecycle",
    "SequentialAgentResolvedModelLayout",
    "SequentialBoundModelEffectCustody",
    "SequentialBoundModelSessionCustody",
]
