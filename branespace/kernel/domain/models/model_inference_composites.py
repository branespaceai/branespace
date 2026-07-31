from __future__ import annotations

from dataclasses import dataclass

from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.substrate.events import require_non_empty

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
