"""Inert declarations for the bounded Python infrastructure package profile."""

import hashlib
import importlib.metadata
import json
import re
from dataclasses import dataclass
from functools import lru_cache

from branespace.bootstrap.storage.packages import StoragePackagePin
from branespace.data_layer.common.native_files import resources
from branespace.kernel.domain.extensions.runtime_artifacts import validate_runtime_artifact_paths
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.plugin_api.infrastructure.core_storage_v1 import CORE_STORAGE_CONTRACT
from branespace.plugin_api.infrastructure.setup_fields_v1 import (
    StorageSetupField,
    storage_setup_fields,
)

from .providers import StorageProviderEligibility

MANIFEST_NAME = "storage-provider.json"
PERSONAL_PROFILE = "personal-core.v1"
PACKAGE_SCHEMA = "branespace.core-storage-package.v1"


@lru_cache(maxsize=1)
def storage_api_digest():
    """Conservative R&D pin of the host kernel and public plugin API, not app code."""
    from .selection import _artifact_digest

    digest = hashlib.sha256(b"branespace.core-storage.python-api.v1\n")
    for name in ("branespace.kernel", "branespace.plugin_api"):
        digest.update(name.encode() + b"\n")
        digest.update(_artifact_digest(resources.files(name)).encode() + b"\n")
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class StoragePackageManifest:
    provider_id: str
    engine: str
    factory: str
    api_digest: str
    destination_kind: str
    destination: str
    artifacts: tuple[str, ...]
    dependencies: tuple[tuple[str, str], ...]
    setup_label: str | None = None
    setup_fields: tuple[StorageSetupField, ...] | None = None
    profile: str = PERSONAL_PROFILE

    @classmethod
    def from_bytes(cls, raw: bytes):
        try:
            if len(raw) > 262144:
                raise ValueError
            value = json.loads(raw, object_pairs_hook=json_object_without_duplicate_keys)
            if type(value) is not dict or set(value) - {"setup"} != {
                "schema",
                "provider_id",
                "engine",
                "profile",
                "contract_id",
                "factory",
                "api_digest",
                "destination_kind",
                "destination",
                "artifacts",
                "dependencies",
            }:
                raise ValueError
            if (value["schema"], value["contract_id"]) != (
                PACKAGE_SCHEMA,
                CORE_STORAGE_CONTRACT,
            ):
                raise ValueError
            StoragePackagePin(
                value["provider_id"],
                "0" * 64,
                value["engine"],
                value["destination_kind"],
                value["destination"],
                profile=value["profile"],
            )
            if (
                type(value["api_digest"]) is not str
                or re.fullmatch(r"[0-9a-f]{64}", value["api_digest"]) is None
            ):
                raise ValueError
            factory = value["factory"]
            if type(factory) is not str or len(factory) > 512 or factory.count(":") != 1:
                raise ValueError
            module, attribute = factory.split(":")
            if any(not part.isidentifier() for part in (*module.split("."), *attribute.split("."))):
                raise ValueError
            artifacts = validate_runtime_artifact_paths(value["artifacts"])
            if not artifacts or MANIFEST_NAME in artifacts:
                raise ValueError
            dependencies = value["dependencies"]
            if type(dependencies) is not dict or len(dependencies) > 32:
                raise ValueError
            for name, version in dependencies.items():
                if (
                    type(name) is not str
                    or re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,127}", name) is None
                    or type(version) is not str
                    or re.fullmatch(r"[a-zA-Z0-9.+!-]{1,128}", version) is None
                ):
                    raise ValueError
            label, fields = None, None
            if value.get("setup") is not None:
                setup = value["setup"]
                if type(setup) is not dict or set(setup) != {"label", "fields"}:
                    raise ValueError
                label = setup["label"]
                if (
                    type(label) is not str
                    or not 1 <= len(label) <= 160
                    or label.strip() != label
                    or any(
                        ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in label
                    )
                ):
                    raise ValueError
                fields = storage_setup_fields(setup["fields"])
                if (value["destination_kind"] == "local-path") != (not fields):
                    raise ValueError
            return cls(
                value["provider_id"],
                value["engine"],
                factory,
                value["api_digest"],
                value["destination_kind"],
                value["destination"],
                artifacts,
                tuple(sorted(dependencies.items())),
                label,
                fields,
                value["profile"],
            )
        except ValueError, TypeError, AttributeError, RecursionError, UnicodeError:
            raise CoreStorageUnavailable(
                "Storage package manifest is invalid or unsupported."
            ) from None

    def require_compatible(self):
        if self.api_digest != storage_api_digest():
            raise CoreStorageUnavailable("Storage package does not match this Core API artifact.")
        for name, version in self.dependencies:
            try:
                installed = importlib.metadata.version(name)
            except importlib.metadata.PackageNotFoundError:
                installed = None
            if installed != version:
                raise CoreStorageUnavailable(
                    "A declared storage package dependency is unavailable."
                )

    def pin(self, artifact_digest):
        return StoragePackagePin(
            self.provider_id,
            artifact_digest,
            self.engine,
            self.destination_kind,
            self.destination,
            profile=self.profile,
        )

    def descriptor(self, artifact_digest):
        return StorageProviderEligibility(
            self.provider_id,
            self.engine,
            self.profile,
            CORE_STORAGE_CONTRACT,
            artifact_digest,
            self.destination,
            self.destination_kind,
        )
