"""Downstream provider requirements and delegation provenance for composite inference."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.substrate.events import (
    EventValidationError,
    require_non_empty,
    validate_payload,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like

MODEL_INFERENCE_DOWNSTREAM_PROVIDER_ROLE = "model.infer.downstream_provider"
MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE = "model.infer.composite.single_hop.v1"


class ModelInferenceCompositeValidationError(ValueError):
    """Raised when a composite model provider contract is invalid."""


@dataclass(frozen=True)
class ModelInferenceDownstreamProviderRequirementDescriptor:
    provider_id: str
    provider_plugin_id: str
    execution_profile: str
    role: str = MODEL_INFERENCE_DOWNSTREAM_PROVIDER_ROLE
    capability_name: str = MODEL_INFER_CAPABILITY_NAME
    required: bool = True

    def __post_init__(self) -> None:
        if self.execution_profile != MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE:
            raise ModelInferenceCompositeValidationError(
                "model inference downstream execution profile is not supported."
            )
        if self.role != MODEL_INFERENCE_DOWNSTREAM_PROVIDER_ROLE:
            raise ModelInferenceCompositeValidationError(
                "role must be model.infer.downstream_provider."
            )
        if self.capability_name != MODEL_INFER_CAPABILITY_NAME:
            raise ModelInferenceCompositeValidationError("capability_name must be model.infer.")
        if self.required is not True:
            raise ModelInferenceCompositeValidationError(
                "model inference downstream provider requirement is required."
            )
        object.__setattr__(
            self,
            "provider_id",
            require_non_empty("provider_id", self.provider_id),
        )
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty("provider_plugin_id", self.provider_plugin_id),
        )
        object.__setattr__(
            self,
            "execution_profile",
            require_non_empty("execution_profile", self.execution_profile),
        )


MODEL_INFERENCE_DELEGATION_INTENT_EVENT_TYPE = "kernel.model.inference.delegation.intent_recorded"
MODEL_INFERENCE_DELEGATION_EVENT_SOURCE = "kernel.model.inference.delegation"
MODEL_INFERENCE_DELEGATION_INTENT_SCHEMA_VERSION = 1

MODEL_INFERENCE_DELEGATION_INTENT_PAYLOAD_FIELDS = frozenset(
    {
        "schema_version",
        "parent_invocation_id",
        "original_caller_plugin_id",
        "delegator_plugin_id",
        "capability_name",
        "primary_provider_id",
        "primary_provider_plugin_id",
        "downstream_provider_id",
        "downstream_provider_plugin_id",
        "selected_model_id",
        "execution_profile",
        "binding_digest",
        "payload_persisted",
        "response_data_persisted",
    }
)

_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


class ModelInferenceDelegationValidationError(ValueError):
    """Raised when delegated model inference metadata violates its contract."""


def model_inference_delegation_intent_payload(
    *,
    parent_invocation_id: str,
    original_caller_plugin_id: str,
    delegator_plugin_id: str,
    primary_provider_id: str,
    primary_provider_plugin_id: str,
    downstream_provider_id: str,
    downstream_provider_plugin_id: str,
    selected_model_id: str,
    execution_profile: str,
    binding_digest: str,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    if payload_persisted is not False:
        raise ModelInferenceDelegationValidationError("payload_persisted must be false.")
    if response_data_persisted is not False:
        raise ModelInferenceDelegationValidationError("response_data_persisted must be false.")

    normalized_digest = _required_text("binding_digest", binding_digest)
    if _DIGEST_PATTERN.fullmatch(normalized_digest) is None:
        raise ModelInferenceDelegationValidationError("binding_digest must be a sha256 digest.")

    payload = {
        "schema_version": MODEL_INFERENCE_DELEGATION_INTENT_SCHEMA_VERSION,
        "parent_invocation_id": _required_text("parent_invocation_id", parent_invocation_id),
        "original_caller_plugin_id": _required_text(
            "original_caller_plugin_id", original_caller_plugin_id
        ),
        "delegator_plugin_id": _required_text("delegator_plugin_id", delegator_plugin_id),
        "capability_name": MODEL_INFER_CAPABILITY_NAME,
        "primary_provider_id": _required_text("primary_provider_id", primary_provider_id),
        "primary_provider_plugin_id": _required_text(
            "primary_provider_plugin_id", primary_provider_plugin_id
        ),
        "downstream_provider_id": _required_text("downstream_provider_id", downstream_provider_id),
        "downstream_provider_plugin_id": _required_text(
            "downstream_provider_plugin_id", downstream_provider_plugin_id
        ),
        "selected_model_id": _required_text("selected_model_id", selected_model_id),
        "execution_profile": _required_text("execution_profile", execution_profile),
        "binding_digest": normalized_digest,
        "payload_persisted": False,
        "response_data_persisted": False,
    }
    try:
        validate_payload(payload)
    except EventValidationError as exc:
        raise ModelInferenceDelegationValidationError(str(exc)) from exc
    return freeze_json_like(payload)


def parse_model_inference_delegation_intent_payload(
    payload: Mapping[str, Any],
) -> Mapping[str, Any]:
    if frozenset(payload) != MODEL_INFERENCE_DELEGATION_INTENT_PAYLOAD_FIELDS:
        raise ModelInferenceDelegationValidationError(
            "delegation intent payload fields do not match schema."
        )
    schema_version = payload["schema_version"]
    if (
        type(schema_version) is not int
        or schema_version != MODEL_INFERENCE_DELEGATION_INTENT_SCHEMA_VERSION
    ):
        raise ModelInferenceDelegationValidationError(
            "delegation intent schema_version is unsupported."
        )
    if payload["capability_name"] != MODEL_INFER_CAPABILITY_NAME:
        raise ModelInferenceDelegationValidationError(
            "delegation intent capability_name must be model.infer."
        )
    return model_inference_delegation_intent_payload(
        parent_invocation_id=payload["parent_invocation_id"],
        original_caller_plugin_id=payload["original_caller_plugin_id"],
        delegator_plugin_id=payload["delegator_plugin_id"],
        primary_provider_id=payload["primary_provider_id"],
        primary_provider_plugin_id=payload["primary_provider_plugin_id"],
        downstream_provider_id=payload["downstream_provider_id"],
        downstream_provider_plugin_id=payload["downstream_provider_plugin_id"],
        selected_model_id=payload["selected_model_id"],
        execution_profile=payload["execution_profile"],
        binding_digest=payload["binding_digest"],
        payload_persisted=payload["payload_persisted"],
        response_data_persisted=payload["response_data_persisted"],
    )


def _required_text(field_name: str, value: Any) -> str:
    try:
        return require_non_empty(field_name, value)
    except EventValidationError as exc:
        raise ModelInferenceDelegationValidationError(str(exc)) from exc
