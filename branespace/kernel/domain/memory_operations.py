from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath
from types import MappingProxyType
from typing import Any
from uuid import UUID

from branespace.kernel.domain.capability_contracts import (
    CANONICAL_JSON_PROTOCOL,
    canonical_json_bytes,
)
from branespace.kernel.domain.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)
from branespace.kernel.domain.permissions import RiskClass

MEMORY_OBSERVE_CAPABILITY_NAME = "memory.observe"
MEMORY_OBSERVE_CONTRACT_ID = "memory.observe.v1"
MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.memory"
MEMORY_OBSERVE_CONTRACT_DIGEST = (
    "sha256:2f1a14b811a5c8f20643c658260d7e383e6a9bd21eeb0541a28bb0aa0fd741b5"
)
MEMORY_OBSERVE_SEMANTIC_PROFILE_ID = "memory.observe.semantics.v1"
MEMORY_OBSERVE_REQUEST_SCHEMA_ID = "memory.observe.request.v1"
MEMORY_OBSERVE_RESPONSE_SCHEMA_ID = "memory.observe.response.v1"
# Provider declarations/descriptors must match these invariants; they grant no authority.
MEMORY_OBSERVE_REQUIRED_RISK_CLASS = RiskClass.HIGH

MEMORY_RECALL_CAPABILITY_NAME = "memory.recall"
MEMORY_RECALL_CONTRACT_ID = "memory.recall.v1"
MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.memory"
MEMORY_RECALL_CONTRACT_DIGEST = (
    "sha256:0d88def57056d52f3c71d3534054882422849303cd2be73d9bfab4299a163ba9"
)
MEMORY_RECALL_SEMANTIC_PROFILE_ID = "memory.recall.semantics.v1"
MEMORY_RECALL_REQUEST_SCHEMA_ID = "memory.recall.request.v1"
MEMORY_RECALL_RESPONSE_SCHEMA_ID = "memory.recall.response.v1"
MEMORY_RECALL_REQUIRED_RISK_CLASS = RiskClass.HIGH

MEMORY_REVECTORIZE_CAPABILITY_NAME = "memory.revectorize"
MEMORY_REVECTORIZE_CONTRACT_ID = "memory.revectorize.v1"
MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.memory"
MEMORY_REVECTORIZE_CONTRACT_DIGEST = (
    "sha256:10a230850fc18d55f2ffb085134d9ab51ffb21d8e0de3ed01b110a7fa92dbbb9"
)
MEMORY_REVECTORIZE_SEMANTIC_PROFILE_ID = "memory.revectorize.semantics.v1"
MEMORY_REVECTORIZE_REQUEST_SCHEMA_ID = "memory.revectorize.request.v1"
MEMORY_REVECTORIZE_RESPONSE_SCHEMA_ID = "memory.revectorize.response.v1"
MEMORY_REVECTORIZE_REQUIRED_RISK_CLASS = RiskClass.HIGH

MEMORY_PROVIDER_DATABASE_FACET_ID = "memory.provider_database.transaction.v1"
MEMORY_PROVIDER_DATABASE_BINDING_SEAL_PROTOCOL = (
    "branespace.memory_provider_database_binding_seal.v1"
)

MEMORY_OPERATION_SCHEMA_VERSION = 1
MEMORY_MAX_INPUT_COUNT = 64
MEMORY_MAX_INPUT_TEXT_CHARACTERS = 32_768
MEMORY_MAX_INPUT_UTF8_BYTES = 8_388_608
MEMORY_RECALL_MAX_ITEM_COUNT = 32
MEMORY_RECALL_MAX_ITEM_TEXT_CHARACTERS = 8_192
MEMORY_RECALL_MAX_OUTPUT_UTF8_BYTES = 1_048_576

_TEXT_REQUEST_FIELDS = frozenset(("schema_version", "input"))
_TEXT_BLOCK_FIELDS = frozenset(("type", "text"))
_OBSERVE_RESPONSE_FIELDS = frozenset(("schema_version", "disposition"))
_OBSERVE_DISPOSITIONS = frozenset(("retained", "declined"))
_RECALL_RESPONSE_FIELDS = frozenset(("schema_version", "items"))
_RECALL_ITEM_FIELDS = frozenset(("text",))
_REVECTORIZE_REQUEST_FIELDS = frozenset(("schema_version",))
_REVECTORIZE_RESPONSE_FIELDS = frozenset(("schema_version", "outcome"))
_REVECTORIZE_OUTCOMES = frozenset(("activated", "already_active"))
_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_VERSION_PATTERN = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_MIGRATION_CHECKSUM_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_MAX_IDENTIFIER_UTF8_BYTES = 255


class MemoryOperationContractValidationError(ValueError):
    """Raised when a Memory operation payload violates its closed v1 contract."""


class MemoryProviderDatabaseBindingValidationError(ValueError):
    """Raised when a host-authored Memory provider database binding is invalid."""


class MemorySettingsActionHostCommandName(StrEnum):
    """Host-owned commands that may be projected from recognized Memory actions."""

    START_REVECTORIZATION = "kernel.memory_revectorizations.start"


class MemoryProviderDatabaseMode(StrEnum):
    """Closed access modes for an operation-scoped own-plugin database facet."""

    READ = "read"
    WRITE = "write"
    MAINTENANCE = "maintenance"


_MEMORY_PROVIDER_DATABASE_MODE_BY_CONTRACT = MappingProxyType(
    {
        (
            MEMORY_RECALL_CAPABILITY_NAME,
            MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
            MEMORY_RECALL_CONTRACT_ID,
            MEMORY_RECALL_CONTRACT_DIGEST,
        ): MemoryProviderDatabaseMode.READ,
        (
            MEMORY_OBSERVE_CAPABILITY_NAME,
            MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
            MEMORY_OBSERVE_CONTRACT_ID,
            MEMORY_OBSERVE_CONTRACT_DIGEST,
        ): MemoryProviderDatabaseMode.WRITE,
        (
            MEMORY_REVECTORIZE_CAPABILITY_NAME,
            MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
            MEMORY_REVECTORIZE_CONTRACT_ID,
            MEMORY_REVECTORIZE_CONTRACT_DIGEST,
        ): MemoryProviderDatabaseMode.MAINTENANCE,
    }
)


@dataclass(frozen=True, slots=True)
class MemoryProviderDatabaseMigration:
    """One ordered, content-free migration identity sealed into a database binding."""

    migration_path: str
    checksum: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "migration_path",
            _validate_memory_provider_database_migration_path(self.migration_path),
        )
        object.__setattr__(
            self,
            "checksum",
            _validate_memory_provider_database_migration_checksum(self.checksum),
        )


@dataclass(frozen=True, slots=True, init=False)
class MemoryProviderDatabaseBinding:
    """Closed host-only identity for one operation-scoped own-plugin database facet."""

    facet_id: str
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    contract_steward_plugin_id: str
    contract_id: str
    contract_digest: str
    mode: MemoryProviderDatabaseMode
    plugin_version: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    activation_event_id: str
    operation_binding_digest: str
    migrations: tuple[MemoryProviderDatabaseMigration, ...]
    seal_digest: str

    def __init__(self) -> None:
        raise TypeError(
            "MemoryProviderDatabaseBinding values must be created by the host sealing function."
        )


def memory_provider_database_mode_for_contract(
    *,
    capability_name: str,
    contract_steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
) -> MemoryProviderDatabaseMode:
    """Return the one admitted database mode for an exact Memory contract tuple."""

    identity = (
        _validate_memory_provider_database_identifier("capability_name", capability_name),
        _validate_memory_provider_database_identifier(
            "contract_steward_plugin_id",
            contract_steward_plugin_id,
        ),
        _validate_memory_provider_database_identifier("contract_id", contract_id),
        _validate_memory_provider_database_sha256("contract_digest", contract_digest),
    )
    try:
        return _MEMORY_PROVIDER_DATABASE_MODE_BY_CONTRACT[identity]
    except KeyError as exc:
        raise MemoryProviderDatabaseBindingValidationError(
            "Memory provider database contract tuple is unsupported."
        ) from exc


def seal_memory_provider_database_binding(
    *,
    provider_id: str,
    provider_plugin_id: str,
    capability_name: str,
    contract_steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
    plugin_version: str,
    activated_manifest_digest: str,
    runtime_artifact_revision: str,
    activation_event_id: str,
    operation_binding_digest: str,
    migrations: tuple[MemoryProviderDatabaseMigration, ...],
) -> MemoryProviderDatabaseBinding:
    """Create a sealed binding from host-selected, content-free identities."""

    normalized_provider_id = _validate_memory_provider_database_identifier(
        "provider_id",
        provider_id,
    )
    normalized_provider_plugin_id = _validate_memory_provider_database_identifier(
        "provider_plugin_id",
        provider_plugin_id,
    )
    if normalized_provider_id == normalized_provider_plugin_id:
        raise MemoryProviderDatabaseBindingValidationError(
            "provider_id must be distinct from provider_plugin_id."
        )

    normalized_capability_name = _validate_memory_provider_database_identifier(
        "capability_name",
        capability_name,
    )
    normalized_steward_plugin_id = _validate_memory_provider_database_identifier(
        "contract_steward_plugin_id",
        contract_steward_plugin_id,
    )
    normalized_contract_id = _validate_memory_provider_database_identifier(
        "contract_id",
        contract_id,
    )
    normalized_contract_digest = _validate_memory_provider_database_sha256(
        "contract_digest",
        contract_digest,
    )
    mode = memory_provider_database_mode_for_contract(
        capability_name=normalized_capability_name,
        contract_steward_plugin_id=normalized_steward_plugin_id,
        contract_id=normalized_contract_id,
        contract_digest=normalized_contract_digest,
    )
    normalized_migrations = _snapshot_memory_provider_database_migrations(migrations)

    binding = object.__new__(MemoryProviderDatabaseBinding)
    for field_name, value in (
        ("facet_id", MEMORY_PROVIDER_DATABASE_FACET_ID),
        ("provider_id", normalized_provider_id),
        ("provider_plugin_id", normalized_provider_plugin_id),
        ("capability_name", normalized_capability_name),
        ("contract_steward_plugin_id", normalized_steward_plugin_id),
        ("contract_id", normalized_contract_id),
        ("contract_digest", normalized_contract_digest),
        ("mode", mode),
        ("plugin_version", _validate_memory_provider_database_version(plugin_version)),
        (
            "activated_manifest_digest",
            _validate_memory_provider_database_sha256(
                "activated_manifest_digest",
                activated_manifest_digest,
            ),
        ),
        (
            "runtime_artifact_revision",
            _validate_memory_provider_database_sha256(
                "runtime_artifact_revision",
                runtime_artifact_revision,
            ),
        ),
        (
            "activation_event_id",
            _validate_memory_provider_database_event_id(activation_event_id),
        ),
        (
            "operation_binding_digest",
            _validate_memory_provider_database_sha256(
                "operation_binding_digest",
                operation_binding_digest,
            ),
        ),
        ("migrations", normalized_migrations),
    ):
        object.__setattr__(binding, field_name, value)
    object.__setattr__(
        binding,
        "seal_digest",
        _memory_provider_database_binding_seal_digest_unchecked(binding),
    )
    return revalidate_memory_provider_database_binding(binding)


def memory_provider_database_binding_seal_digest(
    binding: MemoryProviderDatabaseBinding,
) -> str:
    """Recompute the seal over every immutable binding field except the seal itself."""

    try:
        _validate_memory_provider_database_binding_fields(binding, validate_seal=False)
        return _memory_provider_database_binding_seal_digest_unchecked(binding)
    except MemoryProviderDatabaseBindingValidationError:
        raise
    except (AttributeError, TypeError) as exc:
        raise MemoryProviderDatabaseBindingValidationError(
            "Memory provider database binding shape is invalid."
        ) from exc


def revalidate_memory_provider_database_binding(
    binding: MemoryProviderDatabaseBinding,
) -> MemoryProviderDatabaseBinding:
    """Fail closed when a binding's closed shape or recomputed seal has drifted."""

    try:
        _validate_memory_provider_database_binding_fields(binding, validate_seal=True)
        if _memory_provider_database_binding_seal_digest_unchecked(binding) != binding.seal_digest:
            raise MemoryProviderDatabaseBindingValidationError(
                "Memory provider database binding seal is invalid."
            )
        return binding
    except MemoryProviderDatabaseBindingValidationError:
        raise
    except (AttributeError, TypeError) as exc:
        raise MemoryProviderDatabaseBindingValidationError(
            "Memory provider database binding shape is invalid."
        ) from exc


def _validate_memory_provider_database_binding_fields(
    binding: MemoryProviderDatabaseBinding,
    *,
    validate_seal: bool,
) -> None:
    if type(binding) is not MemoryProviderDatabaseBinding:
        raise MemoryProviderDatabaseBindingValidationError(
            "binding must be a MemoryProviderDatabaseBinding."
        )
    if type(binding.facet_id) is not str or binding.facet_id != MEMORY_PROVIDER_DATABASE_FACET_ID:
        raise MemoryProviderDatabaseBindingValidationError(
            "Memory provider database binding facet_id is unsupported."
        )

    provider_id = _validate_memory_provider_database_identifier(
        "provider_id",
        binding.provider_id,
    )
    provider_plugin_id = _validate_memory_provider_database_identifier(
        "provider_plugin_id",
        binding.provider_plugin_id,
    )
    if provider_id == provider_plugin_id:
        raise MemoryProviderDatabaseBindingValidationError(
            "provider_id must be distinct from provider_plugin_id."
        )

    capability_name = _validate_memory_provider_database_identifier(
        "capability_name",
        binding.capability_name,
    )
    contract_steward_plugin_id = _validate_memory_provider_database_identifier(
        "contract_steward_plugin_id",
        binding.contract_steward_plugin_id,
    )
    contract_id = _validate_memory_provider_database_identifier(
        "contract_id",
        binding.contract_id,
    )
    contract_digest = _validate_memory_provider_database_sha256(
        "contract_digest",
        binding.contract_digest,
    )
    expected_mode = memory_provider_database_mode_for_contract(
        capability_name=capability_name,
        contract_steward_plugin_id=contract_steward_plugin_id,
        contract_id=contract_id,
        contract_digest=contract_digest,
    )
    if type(binding.mode) is not MemoryProviderDatabaseMode or binding.mode is not expected_mode:
        raise MemoryProviderDatabaseBindingValidationError(
            "Memory provider database binding mode does not match its contract."
        )

    _validate_memory_provider_database_version(binding.plugin_version)
    _validate_memory_provider_database_sha256(
        "activated_manifest_digest",
        binding.activated_manifest_digest,
    )
    _validate_memory_provider_database_sha256(
        "runtime_artifact_revision",
        binding.runtime_artifact_revision,
    )
    _validate_memory_provider_database_event_id(binding.activation_event_id)
    _validate_memory_provider_database_sha256(
        "operation_binding_digest",
        binding.operation_binding_digest,
    )
    _snapshot_memory_provider_database_migrations(binding.migrations)
    if validate_seal:
        _validate_memory_provider_database_sha256("seal_digest", binding.seal_digest)


def _memory_provider_database_binding_seal_digest_unchecked(
    binding: MemoryProviderDatabaseBinding,
) -> str:
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": MEMORY_PROVIDER_DATABASE_BINDING_SEAL_PROTOCOL,
        "facet_id": binding.facet_id,
        "provider_id": binding.provider_id,
        "provider_plugin_id": binding.provider_plugin_id,
        "capability_name": binding.capability_name,
        "contract": {
            "steward_plugin_id": binding.contract_steward_plugin_id,
            "contract_id": binding.contract_id,
            "contract_digest": binding.contract_digest,
        },
        "mode": binding.mode.value,
        "plugin_version": binding.plugin_version,
        "activated_manifest_digest": binding.activated_manifest_digest,
        "runtime_artifact_revision": binding.runtime_artifact_revision,
        "activation_event_id": binding.activation_event_id,
        "operation_binding_digest": binding.operation_binding_digest,
        "migrations": [
            {
                "migration_path": migration.migration_path,
                "checksum": migration.checksum,
            }
            for migration in binding.migrations
        ],
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def _snapshot_memory_provider_database_migrations(
    value: Any,
) -> tuple[MemoryProviderDatabaseMigration, ...]:
    if type(value) is not tuple or not value:
        raise MemoryProviderDatabaseBindingValidationError("migrations must be a non-empty tuple.")
    migrations: list[MemoryProviderDatabaseMigration] = []
    seen_paths: set[str] = set()
    for migration in value:
        if type(migration) is not MemoryProviderDatabaseMigration:
            raise MemoryProviderDatabaseBindingValidationError(
                "migrations must contain MemoryProviderDatabaseMigration values."
            )
        migration_path = _validate_memory_provider_database_migration_path(migration.migration_path)
        checksum = _validate_memory_provider_database_migration_checksum(migration.checksum)
        if migration_path in seen_paths:
            raise MemoryProviderDatabaseBindingValidationError("migration paths must be unique.")
        seen_paths.add(migration_path)
        migrations.append(
            MemoryProviderDatabaseMigration(
                migration_path=migration_path,
                checksum=checksum,
            )
        )
    return tuple(migrations)


def _validate_memory_provider_database_identifier(field_name: str, value: Any) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise MemoryProviderDatabaseBindingValidationError(
            f"{field_name} must be a canonical string."
        )
    if (
        len(value.encode("utf-8")) > _MAX_IDENTIFIER_UTF8_BYTES
        or _IDENTIFIER_PATTERN.fullmatch(value) is None
    ):
        raise MemoryProviderDatabaseBindingValidationError(
            f"{field_name} must be a lowercase dotted identifier."
        )
    return value


def _validate_memory_provider_database_version(value: Any) -> str:
    if type(value) is not str or _VERSION_PATTERN.fullmatch(value) is None:
        raise MemoryProviderDatabaseBindingValidationError(
            "plugin_version must use numeric x.y.z format."
        )
    return value


def _validate_memory_provider_database_sha256(field_name: str, value: Any) -> str:
    if type(value) is not str or _SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise MemoryProviderDatabaseBindingValidationError(
            f"{field_name} must be a canonical SHA-256 digest."
        )
    return value


def _validate_memory_provider_database_event_id(value: Any) -> str:
    if type(value) is not str:
        raise MemoryProviderDatabaseBindingValidationError(
            "activation_event_id must be a canonical UUID."
        )
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise MemoryProviderDatabaseBindingValidationError(
            "activation_event_id must be a canonical UUID."
        ) from exc
    if str(parsed) != value:
        raise MemoryProviderDatabaseBindingValidationError(
            "activation_event_id must be a canonical UUID."
        )
    return value


def _validate_memory_provider_database_migration_path(value: Any) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise MemoryProviderDatabaseBindingValidationError(
            "migration_path must be a canonical relative .sql path."
        )
    if (
        "\\" in value
        or "\x00" in value
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
    ):
        raise MemoryProviderDatabaseBindingValidationError(
            "migration_path must be a canonical relative .sql path."
        )
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or path.suffix != ".sql" or str(path) != value:
        raise MemoryProviderDatabaseBindingValidationError(
            "migration_path must be a canonical relative .sql path."
        )
    return value


def _validate_memory_provider_database_migration_checksum(value: Any) -> str:
    if type(value) is not str or _MIGRATION_CHECKSUM_PATTERN.fullmatch(value) is None:
        raise MemoryProviderDatabaseBindingValidationError(
            "migration checksum must be 64 lowercase hexadecimal characters."
        )
    return value


@dataclass(frozen=True, repr=False)
class MemoryObserveRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_memory_observe_request_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryObserveRequest:
        return cls(payload)

    @property
    def text_inputs(self) -> tuple[str, ...]:
        return tuple(block["text"] for block in self.payload["input"])


@dataclass(frozen=True, repr=False)
class MemoryObserveResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_memory_observe_response_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryObserveResponse:
        return cls(payload)

    @property
    def disposition(self) -> str:
        return self.payload["disposition"]


@dataclass(frozen=True, repr=False)
class MemoryRecallRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_memory_recall_request_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryRecallRequest:
        return cls(payload)

    @property
    def text_inputs(self) -> tuple[str, ...]:
        return tuple(block["text"] for block in self.payload["input"])


@dataclass(frozen=True, repr=False)
class MemoryRecallResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_memory_recall_response_payload(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryRecallResponse:
        return cls(payload)

    @property
    def text_items(self) -> tuple[str, ...]:
        return tuple(item["text"] for item in self.payload["items"])


@dataclass(frozen=True, repr=False)
class MemoryRevectorizeRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_memory_revectorize_request_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryRevectorizeRequest:
        return cls(payload)


@dataclass(frozen=True, repr=False)
class MemoryRevectorizeResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_memory_revectorize_response_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> MemoryRevectorizeResponse:
        return cls(payload)

    @property
    def outcome(self) -> str:
        return self.payload["outcome"]


def validate_memory_observe_request_payload(payload: Any) -> Mapping[str, Any]:
    return _validate_text_request(payload, field_name="memory observe request")


def validate_memory_observe_response_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "memory observe response")
    _require_exact_fields(
        contract_payload,
        _OBSERVE_RESPONSE_FIELDS,
        "memory observe response",
    )
    _require_schema_version(contract_payload["schema_version"], "memory observe response")
    disposition = contract_payload["disposition"]
    if not isinstance(disposition, str) or disposition not in _OBSERVE_DISPOSITIONS:
        raise MemoryOperationContractValidationError(
            "memory observe response disposition is unsupported."
        )
    return freeze_json_like(contract_payload)


def validate_memory_recall_request_payload(payload: Any) -> Mapping[str, Any]:
    return _validate_text_request(payload, field_name="memory recall request")


def validate_memory_recall_response_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "memory recall response")
    _require_exact_fields(
        contract_payload,
        _RECALL_RESPONSE_FIELDS,
        "memory recall response",
    )
    _require_schema_version(contract_payload["schema_version"], "memory recall response")

    items = contract_payload["items"]
    if not isinstance(items, list):
        raise MemoryOperationContractValidationError(
            "memory recall response items must be an array."
        )
    if len(items) > MEMORY_RECALL_MAX_ITEM_COUNT:
        raise MemoryOperationContractValidationError(
            "memory recall response item cardinality exceeds the supported range."
        )

    aggregate_utf8_bytes = 0
    for item in items:
        if not isinstance(item, Mapping):
            raise MemoryOperationContractValidationError(
                "memory recall response items must contain objects."
            )
        _require_exact_fields(item, _RECALL_ITEM_FIELDS, "memory recall response item")
        text = item["text"]
        if not isinstance(text, str):
            raise MemoryOperationContractValidationError(
                "memory recall response item text must be a string."
            )
        _require_unicode_scalar_string(text, "memory recall response item text")
        if not 1 <= len(text) <= MEMORY_RECALL_MAX_ITEM_TEXT_CHARACTERS:
            raise MemoryOperationContractValidationError(
                "memory recall response item text length is outside the supported range."
            )
        aggregate_utf8_bytes += len(text.encode("utf-8"))
        if aggregate_utf8_bytes > MEMORY_RECALL_MAX_OUTPUT_UTF8_BYTES:
            raise MemoryOperationContractValidationError(
                "memory recall response exceeds the aggregate UTF-8 byte limit."
            )
    return freeze_json_like(contract_payload)


def validate_memory_revectorize_request_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "memory revectorize request")
    _require_exact_fields(
        contract_payload,
        _REVECTORIZE_REQUEST_FIELDS,
        "memory revectorize request",
    )
    _require_schema_version(contract_payload["schema_version"], "memory revectorize request")
    return freeze_json_like(contract_payload)


def validate_memory_revectorize_response_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "memory revectorize response")
    _require_exact_fields(
        contract_payload,
        _REVECTORIZE_RESPONSE_FIELDS,
        "memory revectorize response",
    )
    _require_schema_version(contract_payload["schema_version"], "memory revectorize response")
    outcome = contract_payload["outcome"]
    if not isinstance(outcome, str) or outcome not in _REVECTORIZE_OUTCOMES:
        raise MemoryOperationContractValidationError(
            "memory revectorize response outcome is unsupported."
        )
    return freeze_json_like(contract_payload)


def _validate_text_request(payload: Any, *, field_name: str) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, field_name)
    _require_exact_fields(contract_payload, _TEXT_REQUEST_FIELDS, field_name)
    _require_schema_version(contract_payload["schema_version"], field_name)

    inputs = contract_payload["input"]
    if not isinstance(inputs, list):
        raise MemoryOperationContractValidationError(f"{field_name} input must be an array.")
    if not 1 <= len(inputs) <= MEMORY_MAX_INPUT_COUNT:
        raise MemoryOperationContractValidationError(
            f"{field_name} input cardinality is outside the supported range."
        )

    aggregate_utf8_bytes = 0
    for block in inputs:
        if not isinstance(block, Mapping):
            raise MemoryOperationContractValidationError(
                f"{field_name} input blocks must be objects."
            )
        _require_exact_fields(block, _TEXT_BLOCK_FIELDS, f"{field_name} input block")
        if block["type"] != "text":
            raise MemoryOperationContractValidationError(
                f"{field_name} input block type is unsupported."
            )
        text = block["text"]
        if not isinstance(text, str):
            raise MemoryOperationContractValidationError(
                f"{field_name} input block text must be a string."
            )
        _require_unicode_scalar_string(text, f"{field_name} input block text")
        if not 1 <= len(text) <= MEMORY_MAX_INPUT_TEXT_CHARACTERS:
            raise MemoryOperationContractValidationError(
                f"{field_name} input block text length is outside the supported range."
            )
        aggregate_utf8_bytes += len(text.encode("utf-8"))
        if aggregate_utf8_bytes > MEMORY_MAX_INPUT_UTF8_BYTES:
            raise MemoryOperationContractValidationError(
                f"{field_name} input exceeds the aggregate UTF-8 byte limit."
            )
    return freeze_json_like(contract_payload)


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise MemoryOperationContractValidationError(f"{field_name} must be a JSON object.")
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise MemoryOperationContractValidationError(
            f"{field_name} must be JSON-compatible."
        ) from exc
    if not isinstance(compatible, dict):
        raise MemoryOperationContractValidationError(f"{field_name} must be a JSON object.")
    return compatible


def _require_exact_fields(
    value: Mapping[str, Any],
    expected: frozenset[str],
    field_name: str,
) -> None:
    if set(value) != expected:
        raise MemoryOperationContractValidationError(f"{field_name} fields are invalid.")


def _require_schema_version(value: Any, field_name: str) -> None:
    if not _is_int(value) or value != MEMORY_OPERATION_SCHEMA_VERSION:
        raise MemoryOperationContractValidationError(f"{field_name} schema_version is unsupported.")


def _require_unicode_scalar_string(value: str, field_name: str) -> None:
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise MemoryOperationContractValidationError(
            f"{field_name} must contain only Unicode scalar values."
        )


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)
