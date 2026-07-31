from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import (
    CANONICAL_JSON_PROTOCOL,
)
from branespace.kernel.domain.memory import (
    _memory_provider_database_validation as _database_validation,
)
from branespace.kernel.domain.memory.memory_operation_authority import (
    MEMORY_OPERATION_MAX_PARTICIPANTS,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CONTRACT_DIGEST,
    MEMORY_REVECTORIZE_CONTRACT_ID,
    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
    MemoryProviderDatabaseMigration,
    MemoryProviderDatabaseMode,
)

MEMORY_ACTIVE_GENERATION_PIN_FACET_ID = "memory.active_generation_pin.v1"
MEMORY_ACTIVE_GENERATION_PIN_DATABASE_BINDING_SEAL_PROTOCOL = (
    "branespace.memory_active_generation_pin_database_binding_seal.v1"
)
MEMORY_REVECTORIZATION_ACTIVE_GENERATION_PIN_DATABASE_BINDING_SEAL_PROTOCOL = (
    "branespace.memory_revectorization_active_generation_pin_database_binding_seal.v1"
)

_ADMITTED_CONTRACTS = frozenset(
    (
        (
            MEMORY_OBSERVE_CAPABILITY_NAME,
            MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
            MEMORY_OBSERVE_CONTRACT_ID,
            MEMORY_OBSERVE_CONTRACT_DIGEST,
        ),
        (
            MEMORY_RECALL_CAPABILITY_NAME,
            MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
            MEMORY_RECALL_CONTRACT_ID,
            MEMORY_RECALL_CONTRACT_DIGEST,
        ),
    )
)

_REVECTORIZATION_CONTRACT = (
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_CONTRACT_STEWARD_PLUGIN_ID,
    MEMORY_REVECTORIZE_CONTRACT_ID,
    MEMORY_REVECTORIZE_CONTRACT_DIGEST,
)


class MemoryActiveGenerationPinDatabaseBindingValidationError(ValueError):
    """Raised when a host-authored active-generation pin DB binding is invalid."""


class MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError(ValueError):
    """Raised when a host-authored revectorization pin DB binding is invalid."""


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRevectorizationStartPinReadPurpose:
    """Closed marker for the one active-generation read during start admission."""

    def __repr__(self) -> str:
        return "<Memory revectorization start pin-read purpose>"


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRevectorizationProviderContextPinReadPurpose:
    """Closed Job authority identity for one provider-context acquisition read."""

    job_id: str
    job_authorization_digest: str
    acquisition_generation: int

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "job_id",
            _validate_revectorization_uuid("job_id", self.job_id),
        )
        object.__setattr__(
            self,
            "job_authorization_digest",
            _validate_revectorization_sha256(
                "job_authorization_digest",
                self.job_authorization_digest,
            ),
        )
        object.__setattr__(
            self,
            "acquisition_generation",
            _validate_revectorization_acquisition_generation(
                self.acquisition_generation,
            ),
        )

    def __repr__(self) -> str:
        return "<Memory revectorization provider-context pin-read purpose>"


MemoryRevectorizationActiveGenerationPinReadPurpose = (
    MemoryRevectorizationStartPinReadPurpose | MemoryRevectorizationProviderContextPinReadPurpose
)


@dataclass(frozen=True, slots=True, init=False, repr=False)
class MemoryActiveGenerationPinDatabaseBinding:
    """Closed host-only identity for the preflight active-generation DB read."""

    facet_id: str
    mode: MemoryProviderDatabaseMode
    caller_plugin_id: str
    caller_activated_manifest_digest: str
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    contract_steward_plugin_id: str
    contract_id: str
    contract_digest: str
    plugin_version: str
    provider_activated_manifest_digest: str
    provider_runtime_artifact_revision: str
    activation_event_id: str
    participant_ordinal: int
    participant_required: bool
    memory_scope_digest: str
    recipient_digest: str
    downstream_flow_digest: str
    policy_digest: str
    limits_digest: str
    operation_nonce: str
    migrations: tuple[MemoryProviderDatabaseMigration, ...]
    seal_digest: str

    def __init__(self) -> None:
        raise TypeError(
            "MemoryActiveGenerationPinDatabaseBinding values must be created "
            "by the host sealing function."
        )

    def __repr__(self) -> str:
        return "<Memory active-generation pin database binding>"


@dataclass(frozen=True, slots=True, init=False, repr=False)
class MemoryRevectorizationActiveGenerationPinDatabaseBinding:
    """Distinct host-only identity for one revectorization preflight read."""

    facet_id: str
    mode: MemoryProviderDatabaseMode
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    contract_steward_plugin_id: str
    contract_id: str
    contract_digest: str
    plugin_version: str
    provider_activated_manifest_digest: str
    provider_runtime_artifact_revision: str
    activation_event_id: str
    memory_scope_digest: str
    operation_nonce: str
    read_purpose: MemoryRevectorizationActiveGenerationPinReadPurpose
    migrations: tuple[MemoryProviderDatabaseMigration, ...]
    seal_digest: str

    def __init__(self) -> None:
        raise TypeError(
            "MemoryRevectorizationActiveGenerationPinDatabaseBinding values must be "
            "created by the host sealing function."
        )

    def __repr__(self) -> str:
        return "<Memory revectorization active-generation pin database binding>"


def seal_memory_active_generation_pin_database_binding(
    *,
    caller_plugin_id: str,
    caller_activated_manifest_digest: str,
    provider_id: str,
    provider_plugin_id: str,
    capability_name: str,
    contract_steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
    plugin_version: str,
    provider_activated_manifest_digest: str,
    provider_runtime_artifact_revision: str,
    activation_event_id: str,
    participant_ordinal: int,
    participant_required: bool,
    memory_scope_digest: str,
    recipient_digest: str,
    downstream_flow_digest: str,
    policy_digest: str,
    limits_digest: str,
    operation_nonce: str,
    migrations: tuple[MemoryProviderDatabaseMigration, ...],
) -> MemoryActiveGenerationPinDatabaseBinding:
    """Seal the exact content-free identity for one preflight DB read."""

    normalized_caller_plugin_id = _validate_identifier(
        "caller_plugin_id",
        caller_plugin_id,
    )
    normalized_provider_id = _validate_identifier("provider_id", provider_id)
    normalized_provider_plugin_id = _validate_identifier(
        "provider_plugin_id",
        provider_plugin_id,
    )
    if normalized_provider_id == normalized_provider_plugin_id:
        raise MemoryActiveGenerationPinDatabaseBindingValidationError(
            "provider_id must be distinct from provider_plugin_id."
        )

    normalized_capability_name = _validate_identifier(
        "capability_name",
        capability_name,
    )
    normalized_steward_plugin_id = _validate_identifier(
        "contract_steward_plugin_id",
        contract_steward_plugin_id,
    )
    normalized_contract_id = _validate_identifier("contract_id", contract_id)
    normalized_contract_digest = _validate_sha256(
        "contract_digest",
        contract_digest,
    )
    if (
        normalized_capability_name,
        normalized_steward_plugin_id,
        normalized_contract_id,
        normalized_contract_digest,
    ) not in _ADMITTED_CONTRACTS:
        raise MemoryActiveGenerationPinDatabaseBindingValidationError(
            "Memory active-generation pin contract tuple is unsupported."
        )

    binding = object.__new__(MemoryActiveGenerationPinDatabaseBinding)
    for field_name, value in (
        ("facet_id", MEMORY_ACTIVE_GENERATION_PIN_FACET_ID),
        ("mode", MemoryProviderDatabaseMode.READ),
        ("caller_plugin_id", normalized_caller_plugin_id),
        (
            "caller_activated_manifest_digest",
            _validate_sha256(
                "caller_activated_manifest_digest",
                caller_activated_manifest_digest,
            ),
        ),
        ("provider_id", normalized_provider_id),
        ("provider_plugin_id", normalized_provider_plugin_id),
        ("capability_name", normalized_capability_name),
        ("contract_steward_plugin_id", normalized_steward_plugin_id),
        ("contract_id", normalized_contract_id),
        ("contract_digest", normalized_contract_digest),
        ("plugin_version", _validate_version(plugin_version)),
        (
            "provider_activated_manifest_digest",
            _validate_sha256(
                "provider_activated_manifest_digest",
                provider_activated_manifest_digest,
            ),
        ),
        (
            "provider_runtime_artifact_revision",
            _validate_sha256(
                "provider_runtime_artifact_revision",
                provider_runtime_artifact_revision,
            ),
        ),
        (
            "activation_event_id",
            _validate_uuid("activation_event_id", activation_event_id),
        ),
        ("participant_ordinal", _validate_participant_ordinal(participant_ordinal)),
        ("participant_required", _validate_participant_required(participant_required)),
        (
            "memory_scope_digest",
            _validate_sha256("memory_scope_digest", memory_scope_digest),
        ),
        (
            "recipient_digest",
            _validate_sha256("recipient_digest", recipient_digest),
        ),
        (
            "downstream_flow_digest",
            _validate_sha256("downstream_flow_digest", downstream_flow_digest),
        ),
        ("policy_digest", _validate_sha256("policy_digest", policy_digest)),
        ("limits_digest", _validate_sha256("limits_digest", limits_digest)),
        ("operation_nonce", _validate_uuid("operation_nonce", operation_nonce)),
        ("migrations", _snapshot_migrations(migrations)),
    ):
        object.__setattr__(binding, field_name, value)
    object.__setattr__(
        binding,
        "seal_digest",
        _memory_active_generation_pin_database_binding_seal_digest_unchecked(binding),
    )
    return revalidate_memory_active_generation_pin_database_binding(binding)


def memory_active_generation_pin_database_binding_seal_digest(
    binding: MemoryActiveGenerationPinDatabaseBinding,
) -> str:
    """Recompute the seal over every immutable field except the seal itself."""

    try:
        _validate_binding_fields(binding, validate_seal=False)
        return _memory_active_generation_pin_database_binding_seal_digest_unchecked(binding)
    except MemoryActiveGenerationPinDatabaseBindingValidationError:
        raise
    except (AttributeError, TypeError) as exc:
        raise MemoryActiveGenerationPinDatabaseBindingValidationError(
            "Memory active-generation pin database binding shape is invalid."
        ) from exc


def revalidate_memory_active_generation_pin_database_binding(
    binding: MemoryActiveGenerationPinDatabaseBinding,
) -> MemoryActiveGenerationPinDatabaseBinding:
    """Fail closed when the binding's exact shape or seal has drifted."""

    try:
        _validate_binding_fields(binding, validate_seal=True)
        expected = _memory_active_generation_pin_database_binding_seal_digest_unchecked(binding)
        if expected != binding.seal_digest:
            raise MemoryActiveGenerationPinDatabaseBindingValidationError(
                "Memory active-generation pin database binding seal is invalid."
            )
        return binding
    except MemoryActiveGenerationPinDatabaseBindingValidationError:
        raise
    except (AttributeError, TypeError) as exc:
        raise MemoryActiveGenerationPinDatabaseBindingValidationError(
            "Memory active-generation pin database binding shape is invalid."
        ) from exc


def seal_memory_revectorization_active_generation_pin_database_binding(
    *,
    provider_id: str,
    provider_plugin_id: str,
    capability_name: str,
    contract_steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
    plugin_version: str,
    provider_activated_manifest_digest: str,
    provider_runtime_artifact_revision: str,
    activation_event_id: str,
    memory_scope_digest: str,
    operation_nonce: str,
    read_purpose: MemoryRevectorizationActiveGenerationPinReadPurpose,
    migrations: tuple[MemoryProviderDatabaseMigration, ...],
) -> MemoryRevectorizationActiveGenerationPinDatabaseBinding:
    """Seal one exact revectorization start or provider-context preflight read."""

    normalized_provider_id = _validate_revectorization_identifier(
        "provider_id",
        provider_id,
    )
    normalized_provider_plugin_id = _validate_revectorization_identifier(
        "provider_plugin_id",
        provider_plugin_id,
    )
    if normalized_provider_id == normalized_provider_plugin_id:
        raise MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError(
            "provider_id must be distinct from provider_plugin_id."
        )
    contract = (
        _validate_revectorization_identifier("capability_name", capability_name),
        _validate_revectorization_identifier(
            "contract_steward_plugin_id",
            contract_steward_plugin_id,
        ),
        _validate_revectorization_identifier("contract_id", contract_id),
        _validate_revectorization_sha256("contract_digest", contract_digest),
    )
    if contract != _REVECTORIZATION_CONTRACT:
        raise MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError(
            "Memory revectorization active-generation pin contract tuple is unsupported."
        )

    binding = object.__new__(MemoryRevectorizationActiveGenerationPinDatabaseBinding)
    for field_name, value in (
        ("facet_id", MEMORY_ACTIVE_GENERATION_PIN_FACET_ID),
        ("mode", MemoryProviderDatabaseMode.READ),
        ("provider_id", normalized_provider_id),
        ("provider_plugin_id", normalized_provider_plugin_id),
        ("capability_name", contract[0]),
        ("contract_steward_plugin_id", contract[1]),
        ("contract_id", contract[2]),
        ("contract_digest", contract[3]),
        ("plugin_version", _validate_revectorization_version(plugin_version)),
        (
            "provider_activated_manifest_digest",
            _validate_revectorization_sha256(
                "provider_activated_manifest_digest",
                provider_activated_manifest_digest,
            ),
        ),
        (
            "provider_runtime_artifact_revision",
            _validate_revectorization_sha256(
                "provider_runtime_artifact_revision",
                provider_runtime_artifact_revision,
            ),
        ),
        (
            "activation_event_id",
            _validate_revectorization_uuid(
                "activation_event_id",
                activation_event_id,
            ),
        ),
        (
            "memory_scope_digest",
            _validate_revectorization_sha256(
                "memory_scope_digest",
                memory_scope_digest,
            ),
        ),
        (
            "operation_nonce",
            _validate_revectorization_uuid("operation_nonce", operation_nonce),
        ),
        ("read_purpose", _snapshot_revectorization_read_purpose(read_purpose)),
        ("migrations", _snapshot_revectorization_migrations(migrations)),
    ):
        object.__setattr__(binding, field_name, value)
    object.__setattr__(
        binding,
        "seal_digest",
        _memory_revectorization_active_generation_pin_database_binding_seal_digest_unchecked(
            binding
        ),
    )
    return revalidate_memory_revectorization_active_generation_pin_database_binding(binding)


def memory_revectorization_active_generation_pin_database_binding_seal_digest(
    binding: MemoryRevectorizationActiveGenerationPinDatabaseBinding,
) -> str:
    """Recompute the revectorization seal over every immutable input field."""

    try:
        _validate_revectorization_binding_fields(binding, validate_seal=False)
        return _memory_revectorization_active_generation_pin_database_binding_seal_digest_unchecked(
            binding
        )
    except MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError:
        raise
    except (AttributeError, TypeError) as exc:
        raise MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError(
            "Memory revectorization active-generation pin database binding shape is invalid."
        ) from exc


def revalidate_memory_revectorization_active_generation_pin_database_binding(
    binding: MemoryRevectorizationActiveGenerationPinDatabaseBinding,
) -> MemoryRevectorizationActiveGenerationPinDatabaseBinding:
    """Fail closed when an exact revectorization preflight seal has drifted."""

    try:
        _validate_revectorization_binding_fields(binding, validate_seal=True)
        expected = (
            _memory_revectorization_active_generation_pin_database_binding_seal_digest_unchecked(
                binding
            )
        )
        if expected != binding.seal_digest:
            raise MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError(
                "Memory revectorization active-generation pin database binding seal is invalid."
            )
        return binding
    except MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError:
        raise
    except (AttributeError, TypeError) as exc:
        raise MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError(
            "Memory revectorization active-generation pin database binding shape is invalid."
        ) from exc


def _validate_revectorization_binding_fields(
    binding: MemoryRevectorizationActiveGenerationPinDatabaseBinding,
    *,
    validate_seal: bool,
) -> None:
    if type(binding) is not MemoryRevectorizationActiveGenerationPinDatabaseBinding:
        raise MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError(
            "binding must be a MemoryRevectorizationActiveGenerationPinDatabaseBinding."
        )
    if (
        type(binding.facet_id) is not str
        or binding.facet_id != MEMORY_ACTIVE_GENERATION_PIN_FACET_ID
    ):
        raise MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError(
            "Memory revectorization active-generation pin database binding facet_id is unsupported."
        )
    if (
        type(binding.mode) is not MemoryProviderDatabaseMode
        or binding.mode is not MemoryProviderDatabaseMode.READ
    ):
        raise MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError(
            "Memory revectorization active-generation pin database binding mode must be read."
        )
    provider_id = _validate_revectorization_identifier(
        "provider_id",
        binding.provider_id,
    )
    provider_plugin_id = _validate_revectorization_identifier(
        "provider_plugin_id",
        binding.provider_plugin_id,
    )
    if provider_id == provider_plugin_id:
        raise MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError(
            "provider_id must be distinct from provider_plugin_id."
        )
    contract = (
        _validate_revectorization_identifier(
            "capability_name",
            binding.capability_name,
        ),
        _validate_revectorization_identifier(
            "contract_steward_plugin_id",
            binding.contract_steward_plugin_id,
        ),
        _validate_revectorization_identifier("contract_id", binding.contract_id),
        _validate_revectorization_sha256(
            "contract_digest",
            binding.contract_digest,
        ),
    )
    if contract != _REVECTORIZATION_CONTRACT:
        raise MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError(
            "Memory revectorization active-generation pin contract tuple is unsupported."
        )
    _validate_revectorization_version(binding.plugin_version)
    _validate_revectorization_sha256(
        "provider_activated_manifest_digest",
        binding.provider_activated_manifest_digest,
    )
    _validate_revectorization_sha256(
        "provider_runtime_artifact_revision",
        binding.provider_runtime_artifact_revision,
    )
    _validate_revectorization_uuid(
        "activation_event_id",
        binding.activation_event_id,
    )
    _validate_revectorization_sha256(
        "memory_scope_digest",
        binding.memory_scope_digest,
    )
    _validate_revectorization_uuid("operation_nonce", binding.operation_nonce)
    _snapshot_revectorization_read_purpose(binding.read_purpose)
    _snapshot_revectorization_migrations(binding.migrations)
    if validate_seal:
        _validate_revectorization_sha256("seal_digest", binding.seal_digest)


def _validate_binding_fields(
    binding: MemoryActiveGenerationPinDatabaseBinding,
    *,
    validate_seal: bool,
) -> None:
    if type(binding) is not MemoryActiveGenerationPinDatabaseBinding:
        raise MemoryActiveGenerationPinDatabaseBindingValidationError(
            "binding must be a MemoryActiveGenerationPinDatabaseBinding."
        )
    if (
        type(binding.facet_id) is not str
        or binding.facet_id != MEMORY_ACTIVE_GENERATION_PIN_FACET_ID
    ):
        raise MemoryActiveGenerationPinDatabaseBindingValidationError(
            "Memory active-generation pin database binding facet_id is unsupported."
        )
    if (
        type(binding.mode) is not MemoryProviderDatabaseMode
        or binding.mode is not MemoryProviderDatabaseMode.READ
    ):
        raise MemoryActiveGenerationPinDatabaseBindingValidationError(
            "Memory active-generation pin database binding mode must be read."
        )

    _validate_identifier("caller_plugin_id", binding.caller_plugin_id)
    _validate_sha256(
        "caller_activated_manifest_digest",
        binding.caller_activated_manifest_digest,
    )
    provider_id = _validate_identifier("provider_id", binding.provider_id)
    provider_plugin_id = _validate_identifier(
        "provider_plugin_id",
        binding.provider_plugin_id,
    )
    if provider_id == provider_plugin_id:
        raise MemoryActiveGenerationPinDatabaseBindingValidationError(
            "provider_id must be distinct from provider_plugin_id."
        )
    contract = (
        _validate_identifier("capability_name", binding.capability_name),
        _validate_identifier(
            "contract_steward_plugin_id",
            binding.contract_steward_plugin_id,
        ),
        _validate_identifier("contract_id", binding.contract_id),
        _validate_sha256("contract_digest", binding.contract_digest),
    )
    if contract not in _ADMITTED_CONTRACTS:
        raise MemoryActiveGenerationPinDatabaseBindingValidationError(
            "Memory active-generation pin contract tuple is unsupported."
        )
    _validate_version(binding.plugin_version)
    _validate_sha256(
        "provider_activated_manifest_digest",
        binding.provider_activated_manifest_digest,
    )
    _validate_sha256(
        "provider_runtime_artifact_revision",
        binding.provider_runtime_artifact_revision,
    )
    _validate_uuid("activation_event_id", binding.activation_event_id)
    _validate_participant_ordinal(binding.participant_ordinal)
    _validate_participant_required(binding.participant_required)
    for field_name in (
        "memory_scope_digest",
        "recipient_digest",
        "downstream_flow_digest",
        "policy_digest",
        "limits_digest",
    ):
        _validate_sha256(field_name, getattr(binding, field_name))
    _validate_uuid("operation_nonce", binding.operation_nonce)
    _snapshot_migrations(binding.migrations)
    if validate_seal:
        _validate_sha256("seal_digest", binding.seal_digest)


def _memory_active_generation_pin_database_binding_seal_digest_unchecked(
    binding: MemoryActiveGenerationPinDatabaseBinding,
) -> str:
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": MEMORY_ACTIVE_GENERATION_PIN_DATABASE_BINDING_SEAL_PROTOCOL,
        "facet_id": binding.facet_id,
        "mode": binding.mode.value,
        "caller": {
            "plugin_id": binding.caller_plugin_id,
            "activated_manifest_digest": binding.caller_activated_manifest_digest,
        },
        "provider": {
            "provider_id": binding.provider_id,
            "provider_plugin_id": binding.provider_plugin_id,
            "plugin_version": binding.plugin_version,
            "activated_manifest_digest": binding.provider_activated_manifest_digest,
            "runtime_artifact_revision": binding.provider_runtime_artifact_revision,
            "activation_event_id": binding.activation_event_id,
        },
        "contract": {
            "capability_name": binding.capability_name,
            "steward_plugin_id": binding.contract_steward_plugin_id,
            "contract_id": binding.contract_id,
            "contract_digest": binding.contract_digest,
        },
        "participant": {
            "ordinal": binding.participant_ordinal,
            "required": binding.participant_required,
        },
        "memory_scope_digest": binding.memory_scope_digest,
        "recipient_digest": binding.recipient_digest,
        "downstream_flow_digest": binding.downstream_flow_digest,
        "policy_digest": binding.policy_digest,
        "limits_digest": binding.limits_digest,
        "operation_nonce": binding.operation_nonce,
        "migrations": [
            {
                "migration_path": migration.migration_path,
                "checksum": migration.checksum,
            }
            for migration in binding.migrations
        ],
    }
    digest = hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()
    return "sha256:" + digest


def _memory_revectorization_active_generation_pin_database_binding_seal_digest_unchecked(
    binding: MemoryRevectorizationActiveGenerationPinDatabaseBinding,
) -> str:
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": (
            MEMORY_REVECTORIZATION_ACTIVE_GENERATION_PIN_DATABASE_BINDING_SEAL_PROTOCOL
        ),
        "facet_id": binding.facet_id,
        "mode": binding.mode.value,
        "provider": {
            "provider_id": binding.provider_id,
            "provider_plugin_id": binding.provider_plugin_id,
            "plugin_version": binding.plugin_version,
            "activated_manifest_digest": binding.provider_activated_manifest_digest,
            "runtime_artifact_revision": binding.provider_runtime_artifact_revision,
            "activation_event_id": binding.activation_event_id,
        },
        "contract": {
            "capability_name": binding.capability_name,
            "steward_plugin_id": binding.contract_steward_plugin_id,
            "contract_id": binding.contract_id,
            "contract_digest": binding.contract_digest,
        },
        "memory_scope_digest": binding.memory_scope_digest,
        "operation_nonce": binding.operation_nonce,
        "read_purpose": _revectorization_read_purpose_payload(binding.read_purpose),
        "migrations": [
            {
                "migration_path": migration.migration_path,
                "checksum": migration.checksum,
            }
            for migration in binding.migrations
        ],
    }
    digest = hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()
    return "sha256:" + digest


def _revectorization_read_purpose_payload(
    purpose: MemoryRevectorizationActiveGenerationPinReadPurpose,
) -> dict[str, str | int]:
    exact = _snapshot_revectorization_read_purpose(purpose)
    if type(exact) is MemoryRevectorizationStartPinReadPurpose:
        return {"kind": "start"}
    if type(exact) is MemoryRevectorizationProviderContextPinReadPurpose:
        return {
            "kind": "provider_context_acquisition",
            "job_id": exact.job_id,
            "job_authorization_digest": exact.job_authorization_digest,
            "acquisition_generation": exact.acquisition_generation,
        }
    raise MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError(
        "Memory revectorization active-generation pin read purpose is unsupported."
    )


def _snapshot_revectorization_read_purpose(
    value: Any,
) -> MemoryRevectorizationActiveGenerationPinReadPurpose:
    if type(value) is MemoryRevectorizationStartPinReadPurpose:
        return MemoryRevectorizationStartPinReadPurpose()
    if type(value) is MemoryRevectorizationProviderContextPinReadPurpose:
        return MemoryRevectorizationProviderContextPinReadPurpose(
            job_id=value.job_id,
            job_authorization_digest=value.job_authorization_digest,
            acquisition_generation=value.acquisition_generation,
        )
    raise MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError(
        "Memory revectorization active-generation pin read purpose is unsupported."
    )


def _snapshot_revectorization_migrations(
    value: Any,
) -> tuple[MemoryProviderDatabaseMigration, ...]:
    normalized = _database_validation.normalize_memory_provider_database_migrations(
        value,
        migration_type=MemoryProviderDatabaseMigration,
        error_type=(MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError),
    )
    return tuple(
        MemoryProviderDatabaseMigration(migration_path=path, checksum=checksum)
        for path, checksum in normalized
    )


def _validate_revectorization_identifier(field_name: str, value: Any) -> str:
    return _database_validation.validate_memory_provider_database_identifier(
        field_name,
        value,
        error_type=(MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError),
    )


def _validate_revectorization_version(value: Any) -> str:
    return _database_validation.validate_memory_provider_database_version(
        value,
        error_type=(MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError),
    )


def _validate_revectorization_sha256(field_name: str, value: Any) -> str:
    return _database_validation.validate_memory_provider_database_sha256(
        field_name,
        value,
        error_type=(MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError),
    )


def _validate_revectorization_uuid(field_name: str, value: Any) -> str:
    return _database_validation.validate_memory_provider_database_uuid(
        field_name,
        value,
        error_type=(MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError),
    )


def _validate_revectorization_acquisition_generation(value: Any) -> int:
    if type(value) is not int or value < 0:
        raise MemoryRevectorizationActiveGenerationPinDatabaseBindingValidationError(
            "acquisition_generation must be a non-negative integer."
        )
    return value


def _snapshot_migrations(value: Any) -> tuple[MemoryProviderDatabaseMigration, ...]:
    normalized = _database_validation.normalize_memory_provider_database_migrations(
        value,
        migration_type=MemoryProviderDatabaseMigration,
        error_type=MemoryActiveGenerationPinDatabaseBindingValidationError,
    )
    return tuple(
        MemoryProviderDatabaseMigration(migration_path=path, checksum=checksum)
        for path, checksum in normalized
    )


def _validate_identifier(field_name: str, value: Any) -> str:
    return _database_validation.validate_memory_provider_database_identifier(
        field_name,
        value,
        error_type=MemoryActiveGenerationPinDatabaseBindingValidationError,
    )


def _validate_version(value: Any) -> str:
    return _database_validation.validate_memory_provider_database_version(
        value,
        error_type=MemoryActiveGenerationPinDatabaseBindingValidationError,
    )


def _validate_sha256(field_name: str, value: Any) -> str:
    return _database_validation.validate_memory_provider_database_sha256(
        field_name,
        value,
        error_type=MemoryActiveGenerationPinDatabaseBindingValidationError,
    )


def _validate_uuid(field_name: str, value: Any) -> str:
    return _database_validation.validate_memory_provider_database_uuid(
        field_name,
        value,
        error_type=MemoryActiveGenerationPinDatabaseBindingValidationError,
    )


def _validate_participant_ordinal(value: Any) -> int:
    if type(value) is not int or value < 0 or value >= MEMORY_OPERATION_MAX_PARTICIPANTS:
        raise MemoryActiveGenerationPinDatabaseBindingValidationError(
            "participant_ordinal is outside the supported range."
        )
    return value


def _validate_participant_required(value: Any) -> bool:
    if type(value) is not bool:
        raise MemoryActiveGenerationPinDatabaseBindingValidationError(
            "participant_required must be boolean."
        )
    return value
