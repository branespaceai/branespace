"""Closed non-secret startup selection. Its contents cannot load arbitrary code."""

import hashlib
import json
import re
from dataclasses import asdict, dataclass, replace

from branespace.kernel.domain.substrate.storage import (
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)

BINDING_SCHEMA = "branespace.core_storage_bootstrap.v2"


@dataclass(frozen=True, slots=True)
class CoreStorageBinding:
    provider_id: str
    profile: str
    contract_id: str
    artifact_digest: str
    destination: str
    store_id: str
    history_id: str
    initialization_id: str
    initial_artifact_digest: str
    selection_revision: int = 1
    destination_digest: str | None = None
    schema: str = BINDING_SCHEMA

    def __post_init__(self) -> None:
        if self.schema != BINDING_SCHEMA:
            raise CoreStorageUnavailable("Core storage binding version is unsupported.")
        for value in (self.provider_id, self.profile, self.contract_id):
            if type(value) is not str or re.fullmatch(r"[a-z0-9_.-]{1,128}", value) is None:
                raise CoreStorageUnavailable("Core storage selection is invalid.")
        if (
            type(self.destination) is not str
            or re.fullmatch(r"[a-zA-Z0-9_./-]{1,256}", self.destination) is None
            or self.destination.startswith("/")
            or any(part in {"", ".", ".."} for part in self.destination.split("/"))
        ):
            raise CoreStorageUnavailable("Core storage destination is invalid.")
        CoreStoreIdentity(
            self.store_id, self.history_id, self.initialization_id, self.artifact_digest
        )
        CoreStoreIdentity(
            self.store_id, self.history_id, self.initialization_id, self.initial_artifact_digest
        )
        if type(self.selection_revision) is not int or not 1 <= self.selection_revision < 2**63:
            raise CoreStorageUnavailable("Core storage selection revision is invalid.")
        if self.selection_revision == 1 and self.artifact_digest != self.initial_artifact_digest:
            raise CoreStorageUnavailable("Core storage initial artifact is inconsistent.")
        if self.destination_digest is not None:
            CoreStoreIdentity(
                self.store_id, self.history_id, self.initialization_id, self.destination_digest
            )

    def to_bytes(self) -> bytes:
        payload = asdict(self)
        if self.destination_digest is None:
            payload.pop("destination_digest")
        return (json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n").encode()

    @classmethod
    def from_bytes(cls, raw: bytes):
        try:
            value = cls(**json.loads(raw))
            if value.to_bytes() != raw:
                raise ValueError
            return value
        except (ValueError, TypeError, UnicodeError) as exc:
            raise CoreStorageUnavailable("Core storage binding is malformed.") from exc

    @property
    def initial_binding(self):
        return replace(self, artifact_digest=self.initial_artifact_digest, selection_revision=1)

    @property
    def identity(self) -> CoreStoreIdentity:
        return CoreStoreIdentity(
            self.store_id,
            self.history_id,
            self.initialization_id,
            hashlib.sha256(self.initial_binding.to_bytes()).hexdigest(),
        )

    @property
    def admitted_revision(self) -> CoreStorageRevision:
        return CoreStorageRevision(
            self.identity,
            self.selection_revision,
            self.artifact_digest,
            hashlib.sha256(self.to_bytes()).hexdigest(),
        )
