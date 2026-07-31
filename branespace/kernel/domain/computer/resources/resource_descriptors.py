from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import (
    Any,
    final,
)

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
    _limits_value,
    _snapshot_limits,
    parse_computer_execution_limits,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceAffordances,
    ComputerResourceDescriptorDeclaration,
    ComputerResourceShellProfile,
    _affordances_value,
    _shell_profile_value,
    _snapshot_affordances,
    _snapshot_shell_profiles,
    parse_computer_resource_affordances,
    parse_computer_resource_shell_profile,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    _DESCRIPTOR_FIELDS,
    _INSPECTION_FIELDS,
    _UNAVAILABLE_CODES,
    COMPUTER_RESOURCE_CONTAINMENT_NONE,
    COMPUTER_RESOURCE_DESCRIPTOR_DIGEST_PROTOCOL,
    COMPUTER_RESOURCE_DESCRIPTOR_SCHEMA_ID,
    COMPUTER_RESOURCE_INSPECTION_RECORD_SCHEMA_ID,
    COMPUTER_RESOURCE_MAX_DESCRIPTOR_CANONICAL_BYTES,
    COMPUTER_RESOURCE_MAX_DISPLAY_LABEL_BYTES,
    COMPUTER_RESOURCE_MAX_SHELL_PROFILES,
    COMPUTER_RESOURCE_PHYSICAL_LOCK_DIGEST_PROTOCOL,
    COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
    COMPUTER_RESOURCE_PRINCIPAL_DIGEST_PROTOCOL,
    COMPUTER_RESOURCE_TARGET_LOCAL_CURRENT_HOST,
    COMPUTER_RESOURCE_TRUSTED_HOST,
    COMPUTER_RESOURCE_UNAVAILABLE_HANDLER_MISSING,
    COMPUTER_RESOURCE_UNAVAILABLE_QUARANTINED,
    COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
    ComputerResourceBindingValidationError,
    _closed_object,
    _platform_contract,
    _require_array,
    _require_array_maximum,
    _require_bool,
    _require_bounded_text,
    _require_literal,
    _require_opaque_revision,
    _require_platform_family,
    _require_platform_field,
    _require_sha256,
    _require_uuid,
    _sha256_envelope,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like


@dataclass(frozen=True, slots=True, init=False, repr=False)
class ComputerResourceDescriptor:
    schema_id: str
    resource_reference: str
    descriptor_revision: str
    descriptor_digest: str
    display_label: str
    target_kind: str
    platform_family: str
    platform_release: str
    platform_build: str
    architecture: str
    contract_steward_plugin_id: str
    contract_id: str
    contract_digest: str
    argument_transport_id: str
    shell_profiles: tuple[ComputerResourceShellProfile, ...]
    principal_class: str
    trust_class: str
    containment: str
    affordances: ComputerResourceAffordances
    limits: ComputerExecutionLimits

    def __init__(self) -> None:
        raise TypeError("ComputerResourceDescriptor values must be host-sealed.")

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(_descriptor_value(self))

    @property
    def digest(self) -> str:
        return self.descriptor_digest

    def __repr__(self) -> str:
        return "<Computer resource descriptor>"


@final
class ComputerResourceMountedSeal:
    """Host-only process-local association for one exact resolved declaration.

    This value deliberately has no schema, payload, digest, equality, or generic
    serialization form. Runtime composition retains it and projects only
    ``descriptor`` to safe surfaces.
    """

    __slots__ = (
        "_activated_manifest_digest",
        "_declaration_snapshot",
        "_descriptor",
        "_host_generation_id",
        "_provider_id",
        "_provider_plugin_id",
        "_runtime_artifact_revision",
        "_runtime_sidecar_contract_digest",
        "_runtime_sidecar_contract_id",
        "_runtime_sidecar_steward_plugin_id",
    )

    def __init__(self) -> None:
        raise TypeError("ComputerResourceMountedSeal values must be host-sealed.")

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("ComputerResourceMountedSeal is immutable.")

    @property
    def descriptor(self) -> ComputerResourceDescriptor:
        return self._descriptor

    def __repr__(self) -> str:
        return "<Computer resource mounted seal>"

    def __reduce__(self) -> Any:
        raise TypeError("ComputerResourceMountedSeal is process-local and non-serializable.")


@dataclass(frozen=True, slots=True, init=False, repr=False)
class ComputerResourceInspectionRecord:
    schema_id: str
    descriptor: ComputerResourceDescriptor
    execution_ready: bool
    unavailable_code: str | None

    def __init__(self) -> None:
        raise TypeError("ComputerResourceInspectionRecord values must be host-authored.")

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(_inspection_value(self))

    def __repr__(self) -> str:
        return "<Computer resource inspection record>"


def parse_computer_resource_descriptor(value: Any) -> ComputerResourceDescriptor:
    payload = _closed_object(value, _DESCRIPTOR_FIELDS, "resource descriptor")
    _require_literal(
        "schema_id",
        payload["schema_id"],
        COMPUTER_RESOURCE_DESCRIPTOR_SCHEMA_ID,
    )
    platform = _require_platform_family(payload["platform_family"])
    shell_values = _require_array(payload["shell_profiles"], "shell_profiles")
    _require_array_maximum(
        shell_values,
        "shell_profiles",
        maximum=COMPUTER_RESOURCE_MAX_SHELL_PROFILES,
    )
    descriptor = _new_descriptor(
        resource_reference=payload["resource_reference"],
        descriptor_revision=payload["descriptor_revision"],
        descriptor_digest=payload["descriptor_digest"],
        display_label=payload["display_label"],
        target_kind=payload["target_kind"],
        platform_family=platform,
        platform_release=payload["platform_release"],
        platform_build=payload["platform_build"],
        architecture=payload["architecture"],
        contract_steward_plugin_id=payload["contract_steward_plugin_id"],
        contract_id=payload["contract_id"],
        contract_digest=payload["contract_digest"],
        argument_transport_id=payload["argument_transport_id"],
        shell_profiles=tuple(
            parse_computer_resource_shell_profile(item, platform_family=platform)
            for item in shell_values
        ),
        principal_class=payload["principal_class"],
        trust_class=payload["trust_class"],
        containment=payload["containment"],
        affordances=parse_computer_resource_affordances(payload["affordances"]),
        limits=parse_computer_execution_limits(
            payload["limits"],
            platform_family=platform,
        ),
    )
    _validate_descriptor(descriptor)
    return descriptor


def revalidate_computer_resource_descriptor(
    value: Any,
) -> ComputerResourceDescriptor:
    if type(value) is not ComputerResourceDescriptor:
        raise ComputerResourceBindingValidationError(
            "descriptor must be a ComputerResourceDescriptor."
        )
    snapshot = parse_computer_resource_descriptor(value.payload)
    if snapshot != value:
        raise ComputerResourceBindingValidationError("resource descriptor is invalid.")
    return value


def computer_resource_descriptor_digest(
    descriptor: ComputerResourceDescriptor,
) -> str:
    revalidate_computer_resource_descriptor(descriptor)
    return _computer_resource_descriptor_digest_unchecked(descriptor)


def inspect_computer_resource(
    descriptor: ComputerResourceDescriptor,
    *,
    resource_quarantined: bool,
    handler_present: bool,
    supervisor_available: bool,
) -> ComputerResourceInspectionRecord:
    revalidate_computer_resource_descriptor(descriptor)
    for field_name, value in (
        ("resource_quarantined", resource_quarantined),
        ("handler_present", handler_present),
        ("supervisor_available", supervisor_available),
    ):
        _require_bool(field_name, value)
    if resource_quarantined:
        unavailable_code = COMPUTER_RESOURCE_UNAVAILABLE_QUARANTINED
    elif not handler_present:
        unavailable_code = COMPUTER_RESOURCE_UNAVAILABLE_HANDLER_MISSING
    elif not supervisor_available:
        unavailable_code = COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR
    else:
        unavailable_code = None
    return _new_inspection_record(
        descriptor=descriptor,
        execution_ready=unavailable_code is None,
        unavailable_code=unavailable_code,
    )


def parse_computer_resource_inspection_record(
    value: Any,
) -> ComputerResourceInspectionRecord:
    payload = _closed_object(value, _INSPECTION_FIELDS, "resource inspection record")
    _require_literal(
        "schema_id",
        payload["schema_id"],
        COMPUTER_RESOURCE_INSPECTION_RECORD_SCHEMA_ID,
    )
    descriptor = parse_computer_resource_descriptor(payload["descriptor"])
    ready = _require_bool("execution_ready", payload["execution_ready"])
    unavailable_code = payload["unavailable_code"]
    if unavailable_code is not None and (
        type(unavailable_code) is not str or unavailable_code not in _UNAVAILABLE_CODES
    ):
        raise ComputerResourceBindingValidationError("unavailable_code is unsupported.")
    if ready != (unavailable_code is None):
        raise ComputerResourceBindingValidationError(
            "execution_ready and unavailable_code are inconsistent."
        )
    return _new_inspection_record(
        descriptor=descriptor,
        execution_ready=ready,
        unavailable_code=unavailable_code,
    )


def computer_resource_principal_digest(
    *,
    platform_family: str,
    host_principal_revision: str,
) -> str:
    platform = _require_platform_family(platform_family)
    revision = _require_opaque_revision(
        "host_principal_revision",
        host_principal_revision,
    )
    return _sha256_envelope(
        COMPUTER_RESOURCE_PRINCIPAL_DIGEST_PROTOCOL,
        "principal",
        {
            "platform_family": platform,
            "principal_class": COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
            "principal_revision": revision,
        },
    )


def computer_resource_physical_lock_id() -> str:
    return _sha256_envelope(
        COMPUTER_RESOURCE_PHYSICAL_LOCK_DIGEST_PROTOCOL,
        "resource",
        {
            "containment": COMPUTER_RESOURCE_CONTAINMENT_NONE,
            "principal_class": COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
            "target_kind": COMPUTER_RESOURCE_TARGET_LOCAL_CURRENT_HOST,
            "trust_class": COMPUTER_RESOURCE_TRUSTED_HOST,
        },
    )


def _validate_descriptor(descriptor: ComputerResourceDescriptor) -> None:
    if type(descriptor) is not ComputerResourceDescriptor:
        raise ComputerResourceBindingValidationError(
            "descriptor must be a ComputerResourceDescriptor."
        )
    _require_literal(
        "schema_id",
        descriptor.schema_id,
        COMPUTER_RESOURCE_DESCRIPTOR_SCHEMA_ID,
    )
    _require_uuid("resource_reference", descriptor.resource_reference)
    revision = _require_sha256("descriptor_revision", descriptor.descriptor_revision)
    digest = _require_sha256("descriptor_digest", descriptor.descriptor_digest)
    if revision != digest:
        raise ComputerResourceBindingValidationError(
            "descriptor_revision must equal descriptor_digest."
        )
    _require_bounded_text(
        "display_label",
        descriptor.display_label,
        maximum_utf8_bytes=COMPUTER_RESOURCE_MAX_DISPLAY_LABEL_BYTES,
        empty=False,
    )
    _require_literal(
        "target_kind",
        descriptor.target_kind,
        COMPUTER_RESOURCE_TARGET_LOCAL_CURRENT_HOST,
    )
    platform = _require_platform_family(descriptor.platform_family)
    _require_platform_field("platform_release", descriptor.platform_release, empty=False)
    _require_platform_field("platform_build", descriptor.platform_build, empty=True)
    _require_platform_field("architecture", descriptor.architecture, empty=False)
    expected_contract_id, expected_contract_digest, expected_transport = _platform_contract(
        platform
    )
    _require_literal(
        "contract_steward_plugin_id",
        descriptor.contract_steward_plugin_id,
        COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    )
    _require_literal("contract_id", descriptor.contract_id, expected_contract_id)
    _require_literal("contract_digest", descriptor.contract_digest, expected_contract_digest)
    _require_literal(
        "argument_transport_id",
        descriptor.argument_transport_id,
        expected_transport,
    )
    _snapshot_shell_profiles(descriptor.shell_profiles, platform_family=platform)
    _snapshot_affordances(descriptor.affordances)
    _snapshot_limits(descriptor.limits, platform_family=platform)
    _require_literal(
        "principal_class",
        descriptor.principal_class,
        COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
    )
    _require_literal(
        "trust_class",
        descriptor.trust_class,
        COMPUTER_RESOURCE_TRUSTED_HOST,
    )
    _require_literal(
        "containment",
        descriptor.containment,
        COMPUTER_RESOURCE_CONTAINMENT_NONE,
    )
    if _computer_resource_descriptor_digest_unchecked(descriptor) != digest:
        raise ComputerResourceBindingValidationError("descriptor digest is invalid.")
    if len(canonical_json_bytes(_descriptor_value(descriptor))) > (
        COMPUTER_RESOURCE_MAX_DESCRIPTOR_CANONICAL_BYTES
    ):
        raise ComputerResourceBindingValidationError(
            "resource descriptor exceeds its canonical byte limit."
        )


def _new_descriptor(**values: Any) -> ComputerResourceDescriptor:
    descriptor = object.__new__(ComputerResourceDescriptor)
    for field_name, value in values.items():
        object.__setattr__(descriptor, field_name, value)
    object.__setattr__(descriptor, "schema_id", COMPUTER_RESOURCE_DESCRIPTOR_SCHEMA_ID)
    return descriptor


def _new_mounted_seal(
    *,
    descriptor: ComputerResourceDescriptor,
    declaration_snapshot: ComputerResourceDescriptorDeclaration,
    host_generation_id: str,
    provider_id: str,
    provider_plugin_id: str,
    activated_manifest_digest: str,
    runtime_artifact_revision: str,
    runtime_sidecar_steward_plugin_id: str,
    runtime_sidecar_contract_id: str,
    runtime_sidecar_contract_digest: str,
) -> ComputerResourceMountedSeal:
    seal = object.__new__(ComputerResourceMountedSeal)
    for field_name, field_value in (
        ("_descriptor", descriptor),
        ("_declaration_snapshot", declaration_snapshot),
        ("_host_generation_id", host_generation_id),
        ("_provider_id", provider_id),
        ("_provider_plugin_id", provider_plugin_id),
        ("_activated_manifest_digest", activated_manifest_digest),
        ("_runtime_artifact_revision", runtime_artifact_revision),
        (
            "_runtime_sidecar_steward_plugin_id",
            runtime_sidecar_steward_plugin_id,
        ),
        ("_runtime_sidecar_contract_id", runtime_sidecar_contract_id),
        ("_runtime_sidecar_contract_digest", runtime_sidecar_contract_digest),
    ):
        object.__setattr__(seal, field_name, field_value)
    return seal


def _new_inspection_record(
    *,
    descriptor: ComputerResourceDescriptor,
    execution_ready: bool,
    unavailable_code: str | None,
) -> ComputerResourceInspectionRecord:
    record = object.__new__(ComputerResourceInspectionRecord)
    object.__setattr__(record, "schema_id", COMPUTER_RESOURCE_INSPECTION_RECORD_SCHEMA_ID)
    object.__setattr__(record, "descriptor", descriptor)
    object.__setattr__(record, "execution_ready", execution_ready)
    object.__setattr__(record, "unavailable_code", unavailable_code)
    return record


def _descriptor_semantic_value(
    descriptor: ComputerResourceDescriptor,
) -> dict[str, Any]:
    return {
        key: value
        for key, value in _descriptor_value(descriptor).items()
        if key not in {"resource_reference", "descriptor_revision", "descriptor_digest"}
    }


def _descriptor_value(descriptor: ComputerResourceDescriptor) -> dict[str, Any]:
    return {
        "schema_id": descriptor.schema_id,
        "resource_reference": descriptor.resource_reference,
        "descriptor_revision": descriptor.descriptor_revision,
        "descriptor_digest": descriptor.descriptor_digest,
        "display_label": descriptor.display_label,
        "target_kind": descriptor.target_kind,
        "platform_family": descriptor.platform_family,
        "platform_release": descriptor.platform_release,
        "platform_build": descriptor.platform_build,
        "architecture": descriptor.architecture,
        "contract_steward_plugin_id": descriptor.contract_steward_plugin_id,
        "contract_id": descriptor.contract_id,
        "contract_digest": descriptor.contract_digest,
        "argument_transport_id": descriptor.argument_transport_id,
        "shell_profiles": [_shell_profile_value(profile) for profile in descriptor.shell_profiles],
        "principal_class": descriptor.principal_class,
        "trust_class": descriptor.trust_class,
        "containment": descriptor.containment,
        "affordances": _affordances_value(descriptor.affordances),
        "limits": _limits_value(descriptor.limits),
    }


def _inspection_value(record: ComputerResourceInspectionRecord) -> dict[str, Any]:
    return {
        "schema_id": record.schema_id,
        "descriptor": _descriptor_value(record.descriptor),
        "execution_ready": record.execution_ready,
        "unavailable_code": record.unavailable_code,
    }


def _computer_resource_descriptor_digest_unchecked(
    descriptor: ComputerResourceDescriptor,
) -> str:
    return _sha256_envelope(
        COMPUTER_RESOURCE_DESCRIPTOR_DIGEST_PROTOCOL,
        "descriptor",
        _descriptor_semantic_value(descriptor),
    )
