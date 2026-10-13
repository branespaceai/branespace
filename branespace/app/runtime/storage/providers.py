"""Application result for native storage setup and maintenance."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class StorageProviderEligibility:
    provider_id: str
    engine: str
    profile: str
    contract_id: str
    artifact_digest: str
    destination: str
    destination_kind: str = "local-path"


@dataclass(frozen=True, slots=True)
class CoreStorageOperationResult:
    engine: str
    location: str
    applied_count: int
