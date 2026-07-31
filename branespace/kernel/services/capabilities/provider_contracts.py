from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractReference,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    IDENTIFIER_PATTERN,
    MAX_CAPABILITY_CONTRACT_IDENTIFIER_BYTES,
    CapabilityContractDeclarationValidationError,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)

MAX_PROVIDER_CONTRACT_CLAIMS = 256

type ProviderContractIdentity = tuple[str, str, str, str]
type ProviderDescriptorIdentity = tuple[str, str, str]

_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


class ProviderContractSidecarValidationError(ValueError):
    """Raised when a runtime provider contract sidecar cannot be materialized."""


@dataclass(frozen=True, slots=True)
class ProviderContractClaim:
    """Exact contract identity supplied by one plugin runtime provider."""

    provider_id: str
    steward_plugin_id: str
    contract_id: str
    contract_digest: str

    def __post_init__(self) -> None:
        provider_id = _require_identifier("provider_id", self.provider_id)
        reference = _require_contract_reference(
            steward_plugin_id=self.steward_plugin_id,
            contract_id=self.contract_id,
            contract_digest=self.contract_digest,
        )
        object.__setattr__(self, "provider_id", provider_id)
        object.__setattr__(self, "steward_plugin_id", reference.steward_plugin_id)
        object.__setattr__(self, "contract_id", reference.contract_id)
        object.__setattr__(self, "contract_digest", reference.contract_digest)


@dataclass(frozen=True, slots=True)
class ActiveCapabilityProviderContractSidecar:
    """Host-enriched contract identity for one active runtime provider."""

    provider_id: str
    provider_plugin_id: str
    capability_name: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    steward_plugin_id: str
    contract_id: str
    contract_digest: str

    def __post_init__(self) -> None:
        claim = ProviderContractClaim(
            provider_id=self.provider_id,
            steward_plugin_id=self.steward_plugin_id,
            contract_id=self.contract_id,
            contract_digest=self.contract_digest,
        )
        provider_plugin_id = _require_identifier("provider_plugin_id", self.provider_plugin_id)
        capability_name = _require_identifier("capability_name", self.capability_name)
        if claim.provider_id == provider_plugin_id:
            raise ProviderContractSidecarValidationError(
                "provider_id must be distinct from provider_plugin_id."
            )
        if not claim.contract_id.startswith(capability_name + "."):
            raise ProviderContractSidecarValidationError(
                "contract_id must match the provider capability prefix."
            )

        object.__setattr__(self, "provider_id", claim.provider_id)
        object.__setattr__(self, "provider_plugin_id", provider_plugin_id)
        object.__setattr__(self, "capability_name", capability_name)
        object.__setattr__(
            self,
            "activated_manifest_digest",
            _require_sha256_digest("activated_manifest_digest", self.activated_manifest_digest),
        )
        object.__setattr__(
            self,
            "runtime_artifact_revision",
            _require_sha256_digest("runtime_artifact_revision", self.runtime_artifact_revision),
        )
        object.__setattr__(self, "steward_plugin_id", claim.steward_plugin_id)
        object.__setattr__(self, "contract_id", claim.contract_id)
        object.__setattr__(self, "contract_digest", claim.contract_digest)


def provider_contract_identity(
    value: ProviderContractClaim | ActiveCapabilityProviderContractSidecar,
) -> ProviderContractIdentity:
    """Return the ADR-118 identity used for duplicate detection and ordering."""

    if type(value) not in {ProviderContractClaim, ActiveCapabilityProviderContractSidecar}:
        raise TypeError("value must be a provider contract claim or sidecar.")
    return (
        value.provider_id,
        value.steward_plugin_id,
        value.contract_id,
        value.contract_digest,
    )


def materialize_provider_contract_sidecars(
    *,
    claims: Iterable[ProviderContractClaim],
    provider_descriptors: Iterable[ActiveCapabilityProviderDescriptor],
    activated_manifest_digest: str,
    runtime_artifact_revision: str,
) -> tuple[ActiveCapabilityProviderContractSidecar, ...]:
    """Validate plugin claims and enrich them with one host runtime generation."""

    manifest_digest = _require_sha256_digest("activated_manifest_digest", activated_manifest_digest)
    artifact_revision = _require_sha256_digest(
        "runtime_artifact_revision", runtime_artifact_revision
    )
    claim_snapshot = _snapshot_claims(claims)
    descriptor_snapshot = _snapshot_provider_descriptors(provider_descriptors)

    sidecars: list[ActiveCapabilityProviderContractSidecar] = []
    provider_plugin_id: str | None = None
    for claim in claim_snapshot:
        matching_descriptors = tuple(
            descriptor for descriptor in descriptor_snapshot if descriptor[0] == claim.provider_id
        )
        if len(matching_descriptors) != 1:
            raise ProviderContractSidecarValidationError(
                "provider contract claim must match exactly one provider descriptor."
            )
        descriptor = matching_descriptors[0]

        if provider_plugin_id is None:
            provider_plugin_id = descriptor[1]
        elif descriptor[1] != provider_plugin_id:
            raise ProviderContractSidecarValidationError(
                "provider contract claims must belong to one provider plugin."
            )

        sidecars.append(
            ActiveCapabilityProviderContractSidecar(
                provider_id=descriptor[0],
                provider_plugin_id=descriptor[1],
                capability_name=descriptor[2],
                activated_manifest_digest=manifest_digest,
                runtime_artifact_revision=artifact_revision,
                steward_plugin_id=claim.steward_plugin_id,
                contract_id=claim.contract_id,
                contract_digest=claim.contract_digest,
            )
        )

    return tuple(sorted(sidecars, key=provider_contract_identity))


def _snapshot_claims(
    claims: Iterable[ProviderContractClaim],
) -> tuple[ProviderContractClaim, ...]:
    snapshot: list[ProviderContractClaim] = []
    identities: set[ProviderContractIdentity] = set()
    for claim in claims:
        if len(snapshot) == MAX_PROVIDER_CONTRACT_CLAIMS:
            raise ProviderContractSidecarValidationError(
                "provider contract claims exceed the per-plugin limit."
            )
        if type(claim) is not ProviderContractClaim:
            raise ProviderContractSidecarValidationError(
                "provider contract claims must contain ProviderContractClaim values."
            )
        identity = provider_contract_identity(claim)
        if identity in identities:
            raise ProviderContractSidecarValidationError(
                "provider contract claim identity must be unique."
            )
        identities.add(identity)
        snapshot.append(claim)
    return tuple(snapshot)


def _snapshot_provider_descriptors(
    descriptors: Iterable[ActiveCapabilityProviderDescriptor],
) -> tuple[ProviderDescriptorIdentity, ...]:
    snapshot: list[ProviderDescriptorIdentity] = []
    for descriptor in descriptors:
        if type(descriptor) is not ActiveCapabilityProviderDescriptor:
            raise ProviderContractSidecarValidationError(
                "provider_descriptors must contain ActiveCapabilityProviderDescriptor values."
            )
        provider_id = _require_identifier(
            "provider descriptor provider_id",
            object.__getattribute__(descriptor, "provider_id"),
        )
        provider_plugin_id = _require_identifier(
            "provider descriptor provider_plugin_id",
            object.__getattribute__(descriptor, "provider_plugin_id"),
        )
        capability_name = _require_identifier(
            "provider descriptor capability_name",
            object.__getattribute__(descriptor, "capability_name"),
        )
        if provider_id == provider_plugin_id:
            raise ProviderContractSidecarValidationError(
                "provider descriptor provider_id must differ from provider_plugin_id."
            )
        snapshot.append((provider_id, provider_plugin_id, capability_name))
    return tuple(snapshot)


def _require_contract_reference(
    *,
    steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
) -> CapabilityContractReference:
    try:
        return CapabilityContractReference(
            steward_plugin_id=steward_plugin_id,
            contract_id=contract_id,
            contract_digest=contract_digest,
        )
    except CapabilityContractDeclarationValidationError as exc:
        raise ProviderContractSidecarValidationError(str(exc)) from exc


def _require_identifier(field_name: str, value: object) -> str:
    snapshot, encoded = _snapshot_unicode_scalar_string(field_name, value)
    if (
        not snapshot
        or len(encoded) > MAX_CAPABILITY_CONTRACT_IDENTIFIER_BYTES
        or IDENTIFIER_PATTERN.fullmatch(snapshot) is None
    ):
        raise ProviderContractSidecarValidationError(
            f"{field_name} must be a lowercase dotted identifier within the ADR-117 limit."
        )
    return snapshot


def _require_sha256_digest(field_name: str, value: object) -> str:
    snapshot, _ = _snapshot_unicode_scalar_string(field_name, value)
    if len(snapshot) != 71 or _SHA256_DIGEST_PATTERN.fullmatch(snapshot) is None:
        raise ProviderContractSidecarValidationError(
            f"{field_name} must be a lowercase SHA-256 digest."
        )
    return snapshot


def _snapshot_unicode_scalar_string(field_name: str, value: object) -> tuple[str, bytes]:
    if not isinstance(value, str):
        raise ProviderContractSidecarValidationError(f"{field_name} must be a string.")
    snapshot = value if type(value) is str else str.__str__(value)
    try:
        encoded = str.encode(snapshot, "utf-8", "strict")
    except UnicodeEncodeError as exc:
        raise ProviderContractSidecarValidationError(
            f"{field_name} must contain only Unicode scalar values."
        ) from exc
    return snapshot, encoded
