"""Provider-neutral acquisition contract. Host custody/disclosure are separate."""

from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    COMPUTER_ARTIFACT_ACQUISITION_CAPABILITY_NAME,
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST,
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID,
    COMPUTER_ARTIFACT_ACQUISITION_MAX_BYTES,
    COMPUTER_ARTIFACT_ACQUISITION_STEWARD_PLUGIN_ID,
    ComputerArtifactAcquisitionRequest,
    ComputerArtifactAcquisitionResponse,
    ComputerArtifactAcquisitionValidationError,
)
from branespace.kernel.domain.computer.resources.artifact_acquisition_context import (
    ComputerArtifactAcquisitionProviderContext,
)

__all__ = (
    "COMPUTER_ARTIFACT_ACQUISITION_CAPABILITY_NAME",
    "COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID",
    "COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST",
    "COMPUTER_ARTIFACT_ACQUISITION_MAX_BYTES",
    "COMPUTER_ARTIFACT_ACQUISITION_STEWARD_PLUGIN_ID",
    "ComputerArtifactAcquisitionRequest",
    "ComputerArtifactAcquisitionResponse",
    "ComputerArtifactAcquisitionValidationError",
    "ComputerArtifactAcquisitionProviderContext",
)
