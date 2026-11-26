from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from branespace.app.runtime.computer.recipe import validate_computer_execution_handler
from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    COMPUTER_ARTIFACT_ACQUISITION_CAPABILITY_NAME,
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST,
    COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID,
    COMPUTER_ARTIFACT_ACQUISITION_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_REQUIRED_RISK_CLASS,
)
from branespace.kernel.services.capabilities.registry import CapabilityRegistrationError

from ..loading.dtos import require_non_empty
from .computer_facets import ComputerResourceResolverReference


@dataclass(frozen=True, slots=True)
class ComputerArtifactAcquisitionDeclaration:
    provider_id: str
    acquisition_provider_id: str
    confined_posix_folder_reads: bool = False


@dataclass(frozen=True)
class ComputerRuntimeRegistration:
    _computer_resource_resolvers: list[ComputerResourceResolverReference] = field(
        default_factory=list, init=False
    )
    _computer_artifact_acquisitions: list[ComputerArtifactAcquisitionDeclaration] = field(
        default_factory=list, init=False
    )

    @property
    def computer_resource_resolvers(self) -> tuple[ComputerResourceResolverReference, ...]:
        return tuple(self._computer_resource_resolvers)

    def declare_computer_resource_resolver(
        self,
        *,
        provider_id: str,
        resolver: Callable[[], Any],
    ) -> None:
        try:
            normalized_provider_id = require_non_empty("provider_id", provider_id)
        except ValueError as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        matching_providers = tuple(
            descriptor
            for descriptor in self._provider_descriptors
            if descriptor.provider_id == normalized_provider_id
            and descriptor.provider_plugin_id == self.plugin_id
        )
        if len(matching_providers) != 1:
            raise CapabilityRegistrationError(
                "computer resource resolver provider is not registered exactly once."
            )
        provider = matching_providers[0]
        if provider.capability_name != COMPUTER_EXECUTE_CAPABILITY_NAME:
            raise CapabilityRegistrationError(
                "computer resource resolver provider must provide computer.execute."
            )
        if provider.risk_class is not COMPUTER_EXECUTE_REQUIRED_RISK_CLASS:
            raise CapabilityRegistrationError(
                "computer.execute provider must be registered at critical risk."
            )
        if any(
            reference.provider_id == normalized_provider_id
            for reference in self._computer_resource_resolvers
        ):
            raise CapabilityRegistrationError("computer resource resolver is already declared.")
        try:
            reference = ComputerResourceResolverReference(
                provider_id=normalized_provider_id,
                provider_plugin_id=self.plugin_id,
                capability_name=provider.capability_name,
                resolver=resolver,
            )
        except (TypeError, ValueError) as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        self._computer_resource_resolvers.append(reference)

    @property
    def computer_artifact_acquisitions(self) -> tuple[ComputerArtifactAcquisitionDeclaration, ...]:
        return tuple(self._computer_artifact_acquisitions)

    def declare_computer_artifact_acquisition(
        self,
        *,
        provider_id: str,
        acquisition_provider_id: str,
        steward_plugin_id: str,
        contract_id: str,
        contract_digest: str,
        handler: Callable[..., Any],
        confined_posix_folder_reads: bool = False,
    ) -> None:
        parent = tuple(
            item for item in self._provider_descriptors if item.provider_id == provider_id
        )
        if (
            any(
                type(value) is not str
                for value in (
                    provider_id,
                    acquisition_provider_id,
                    steward_plugin_id,
                    contract_id,
                    contract_digest,
                )
            )
            or type(confined_posix_folder_reads) is not bool
            or len(parent) != 1
            or parent[0].capability_name != COMPUTER_EXECUTE_CAPABILITY_NAME
            or parent[0].risk_class is not COMPUTER_EXECUTE_REQUIRED_RISK_CLASS
            or provider_id == acquisition_provider_id
            or any(
                item.provider_id == provider_id
                or item.acquisition_provider_id == acquisition_provider_id
                for item in self._computer_artifact_acquisitions
            )
            or (steward_plugin_id, contract_id, contract_digest)
            != (
                COMPUTER_ARTIFACT_ACQUISITION_STEWARD_PLUGIN_ID,
                COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_ID,
                COMPUTER_ARTIFACT_ACQUISITION_CONTRACT_DIGEST,
            )
        ):
            raise CapabilityRegistrationError("computer artifact acquisition binding is invalid.")
        validate_computer_execution_handler(handler)
        self.provide_capability(
            provider_id=acquisition_provider_id,
            capability_name=COMPUTER_ARTIFACT_ACQUISITION_CAPABILITY_NAME,
            risk_class=COMPUTER_EXECUTE_REQUIRED_RISK_CLASS,
            handler=handler,
        )
        self.declare_provider_contract(
            provider_id=acquisition_provider_id,
            steward_plugin_id=steward_plugin_id,
            contract_id=contract_id,
            contract_digest=contract_digest,
        )
        self._computer_artifact_acquisitions.append(
            ComputerArtifactAcquisitionDeclaration(
                provider_id, acquisition_provider_id, confined_posix_folder_reads
            )
        )
