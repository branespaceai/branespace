from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath
from types import MappingProxyType
from typing import Any, final
from uuid import RFC_4122, UUID

from branespace.kernel.domain.capability_contracts import (
    CANONICAL_JSON_PROTOCOL,
    canonical_json_bytes,
)
from branespace.kernel.domain.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
    COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    ComputerExecutionContractValidationError,
    ComputerExecutionRequest,
    render_windows_msvcrt_command_line,
)
from branespace.kernel.domain.json_values import FrozenJsonArray, freeze_json_like

COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID = "computer.resource.declaration.trusted_host.v1"
COMPUTER_RESOURCE_DESCRIPTOR_SCHEMA_ID = "computer.resource.descriptor.trusted_host.v1"
COMPUTER_RESOURCE_INSPECTION_RECORD_SCHEMA_ID = "computer.resource.inspect_record.v1"
COMPUTER_EXECUTION_DIRECT_PROFILE_ID = "computer.execute.direct_supervised.v1"
COMPUTER_EXECUTION_BINDING_SCHEMA_ID = "computer.execute.binding.trusted_host.v1"
COMPUTER_EXECUTION_LIMITS_SCHEMA_ID = "computer.execute.limits.direct_supervised.v1"
COMPUTER_EXECUTION_DIRECT_POLICY_SCHEMA_ID = "computer.execute.policy.direct_supervised.v1"

COMPUTER_RESOURCE_DESCRIPTOR_DIGEST_PROTOCOL = "computer.resource.descriptor_digest.v1"
COMPUTER_RESOURCE_PRINCIPAL_DIGEST_PROTOCOL = "computer.resource.principal_digest.v1"
COMPUTER_RESOURCE_PHYSICAL_LOCK_DIGEST_PROTOCOL = "computer.resource.physical_lock_digest.v1"
COMPUTER_EXECUTION_LIMITS_DIGEST_PROTOCOL = "computer.execute.limits_digest.v1"
COMPUTER_EXECUTION_POLICY_DIGEST_PROTOCOL = "computer.execute.policy_digest.v1"
COMPUTER_EXECUTION_BINDING_DIGEST_PROTOCOL = "computer.execute.binding_digest.v1"

COMPUTER_RESOURCE_TARGET_LOCAL_CURRENT_HOST = "local_current_host"
COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER = "current_user"
COMPUTER_RESOURCE_TRUSTED_HOST = "trusted_host"
COMPUTER_RESOURCE_CONTAINMENT_NONE = "none"
COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV = "posix_argv"
COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_WINDOWS_MSVCRT = "windows_create_process_msvcrt"
COMPUTER_RESOURCE_PLATFORM_MACOS = "macos"
COMPUTER_RESOURCE_PLATFORM_LINUX = "linux"
COMPUTER_RESOURCE_PLATFORM_WINDOWS = "windows"

COMPUTER_EXECUTION_DIRECT_ACTOR_ID = "local.node.operator"
COMPUTER_EXECUTION_DIRECT_ALLOWED_ORIGINS = ("local.cli", "local.http")
COMPUTER_EXECUTION_DIRECT_RISK_CLASS = "critical"
COMPUTER_EXECUTION_DIRECT_PRESENTER_ID = "computer.execute.presenter.local_cli_controlling_tty.v1"
COMPUTER_EXECUTION_DIRECT_APPROVAL_METHOD = (
    "computer.execute.approval.controlling_tty_exact_phrase.v1"
)

COMPUTER_RESOURCE_UNAVAILABLE_QUARANTINED = "resource_quarantined"
COMPUTER_RESOURCE_UNAVAILABLE_HANDLER_MISSING = "handler_missing"
COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR = "supervisor_unavailable"

COMPUTER_RESOURCE_MAX_DESCRIPTOR_CANONICAL_BYTES = 32_768
COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS = 256
COMPUTER_RESOURCE_MAX_SHELL_PROFILES = 16
COMPUTER_RESOURCE_MAX_IDENTIFIER_BYTES = 255
COMPUTER_RESOURCE_MAX_OPAQUE_REVISION_BYTES = 255
COMPUTER_RESOURCE_MAX_DISPLAY_LABEL_BYTES = 256
COMPUTER_RESOURCE_MAX_PLATFORM_FIELD_BYTES = 128
COMPUTER_RESOURCE_MAX_EXECUTABLE_BYTES = 4_096

COMPUTER_EXECUTION_MAX_DEADLINE_MILLISECONDS = 120_000
COMPUTER_EXECUTION_MAX_STREAM_BYTES = 786_432
COMPUTER_EXECUTION_MAX_ARGUMENT_COUNT = 128
COMPUTER_EXECUTION_MAX_ARGUMENT_BYTES = 8_192
COMPUTER_EXECUTION_MAX_AGGREGATE_ARGUMENT_BYTES = 65_536
COMPUTER_EXECUTION_WINDOWS_COMMAND_LINE_LIMIT = 32_767
COMPUTER_EXECUTION_DIRECT_CHALLENGE_LIFETIME_SECONDS = 300

_IDENTIFIER_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$")
_SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
_PLATFORM_FAMILIES = frozenset(
    (
        COMPUTER_RESOURCE_PLATFORM_MACOS,
        COMPUTER_RESOURCE_PLATFORM_LINUX,
        COMPUTER_RESOURCE_PLATFORM_WINDOWS,
    )
)
_POSIX_PLATFORM_FAMILIES = frozenset(
    (COMPUTER_RESOURCE_PLATFORM_MACOS, COMPUTER_RESOURCE_PLATFORM_LINUX)
)
_UNAVAILABLE_CODES = frozenset(
    (
        COMPUTER_RESOURCE_UNAVAILABLE_QUARANTINED,
        COMPUTER_RESOURCE_UNAVAILABLE_HANDLER_MISSING,
        COMPUTER_RESOURCE_UNAVAILABLE_SUPERVISOR,
    )
)

_DECLARATION_FIELDS = frozenset(
    (
        "schema_id",
        "provider_resource_id",
        "provider_principal_revision",
        "display_label",
        "target_kind",
        "platform_family",
        "platform_release",
        "platform_build",
        "architecture",
        "shell_profiles",
        "principal_class",
        "trust_class",
        "containment",
        "affordances",
        "limits",
    )
)
_SHELL_PROFILE_FIELDS = frozenset(
    ("shell_profile_id", "executable", "executable_revision", "dialect_id")
)
_AFFORDANCE_FIELDS = frozenset(
    (
        "filesystem",
        "network",
        "persistence",
        "stdin",
        "pty",
        "streaming",
        "background",
        "descendant_lifetime",
    )
)
_LIMIT_FIELDS = frozenset(
    (
        "schema_id",
        "deadline_milliseconds",
        "stdout_bytes",
        "stderr_bytes",
        "argument_count",
        "argument_bytes",
        "aggregate_argument_bytes",
        "command_line_limit",
        "command_line_unit",
        "concurrency",
    )
)
_DESCRIPTOR_FIELDS = frozenset(
    (
        "schema_id",
        "resource_reference",
        "descriptor_revision",
        "descriptor_digest",
        "display_label",
        "target_kind",
        "platform_family",
        "platform_release",
        "platform_build",
        "architecture",
        "contract_steward_plugin_id",
        "contract_id",
        "contract_digest",
        "argument_transport_id",
        "shell_profiles",
        "principal_class",
        "trust_class",
        "containment",
        "affordances",
        "limits",
    )
)
_INSPECTION_FIELDS = frozenset(("schema_id", "descriptor", "execution_ready", "unavailable_code"))
_POLICY_FIELDS = frozenset(
    (
        "schema_id",
        "profile_id",
        "actor_id",
        "allowed_origins",
        "risk_class",
        "trust_class",
        "containment",
        "presenter_id",
        "approval_method",
        "challenge_lifetime_seconds",
        "limits_digest",
    )
)
_BINDING_FIELDS = frozenset(
    (
        "schema_id",
        "profile_id",
        "capability_name",
        "host_generation_id",
        "provider_id",
        "provider_plugin_id",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "contract_steward_plugin_id",
        "contract_id",
        "contract_digest",
        "runtime_sidecar_steward_plugin_id",
        "runtime_sidecar_contract_id",
        "runtime_sidecar_contract_digest",
        "resource_reference",
        "provider_resource_id",
        "resource_descriptor_revision",
        "resource_descriptor_digest",
        "physical_resource_lock_id",
        "platform_family",
        "principal_class",
        "principal_digest",
        "trust_class",
        "containment",
        "policy_digest",
        "limits_digest",
        "binding_digest",
    )
)


class ComputerResourceBindingValidationError(ValueError):
    """Raised when a direct-supervised resource value fails its closed contract."""


@dataclass(frozen=True, slots=True, repr=False)
class ComputerResourceShellProfile:
    shell_profile_id: str
    executable: str
    executable_revision: str
    dialect_id: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "shell_profile_id",
            _require_identifier("shell_profile_id", self.shell_profile_id),
        )
        object.__setattr__(
            self,
            "executable",
            _require_executable_text(self.executable),
        )
        if not (
            PurePosixPath(self.executable).is_absolute()
            or PureWindowsPath(self.executable).is_absolute()
        ):
            raise ComputerResourceBindingValidationError(
                "shell profile executable must be an absolute POSIX or Windows path."
            )
        object.__setattr__(
            self,
            "executable_revision",
            _require_opaque_revision("executable_revision", self.executable_revision),
        )
        object.__setattr__(
            self,
            "dialect_id",
            _require_identifier("dialect_id", self.dialect_id),
        )

    @classmethod
    def from_payload(
        cls,
        value: Any,
        *,
        platform_family: str,
    ) -> ComputerResourceShellProfile:
        return parse_computer_resource_shell_profile(
            value,
            platform_family=platform_family,
        )

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(_shell_profile_value(self))

    def __repr__(self) -> str:
        return "<Computer resource shell profile>"


@dataclass(frozen=True, slots=True, repr=False)
class ComputerExecutionLimits:
    schema_id: str
    deadline_milliseconds: int
    stdout_bytes: int
    stderr_bytes: int
    argument_count: int
    argument_bytes: int
    aggregate_argument_bytes: int
    command_line_limit: int | None
    command_line_unit: str
    concurrency: int

    def __post_init__(self) -> None:
        _validate_limits_fields(self)

    @classmethod
    def from_payload(
        cls,
        value: Any,
        *,
        platform_family: str | None = None,
    ) -> ComputerExecutionLimits:
        return parse_computer_execution_limits(value, platform_family=platform_family)

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(_limits_value(self))

    @property
    def digest(self) -> str:
        return computer_execution_limits_digest(self)

    def __repr__(self) -> str:
        return "<Computer execution limits>"


@dataclass(frozen=True, slots=True, repr=False)
class ComputerResourceAffordances:
    filesystem: str
    network: str
    persistence: str
    stdin: str
    pty: str
    streaming: str
    background: str
    descendant_lifetime: str

    def __post_init__(self) -> None:
        expected = (
            ("filesystem", self.filesystem, "ambient"),
            ("network", self.network, "ambient"),
            ("persistence", self.persistence, "ambient"),
            ("stdin", self.stdin, "eof"),
            ("pty", self.pty, "unsupported"),
            ("streaming", self.streaming, "buffered"),
            ("background", self.background, "unsupported"),
            ("descendant_lifetime", self.descendant_lifetime, "unmanaged"),
        )
        for field_name, value, literal in expected:
            _require_literal(field_name, value, literal)

    @classmethod
    def from_payload(cls, value: Any) -> ComputerResourceAffordances:
        return parse_computer_resource_affordances(value)

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(_affordances_value(self))

    def __repr__(self) -> str:
        return "<Computer resource affordances>"


@dataclass(frozen=True, slots=True, repr=False)
class ComputerResourceDescriptorDeclaration:
    schema_id: str
    provider_resource_id: str
    provider_principal_revision: str
    display_label: str
    target_kind: str
    platform_family: str
    platform_release: str
    platform_build: str
    architecture: str
    shell_profiles: tuple[ComputerResourceShellProfile, ...]
    principal_class: str
    trust_class: str
    containment: str
    affordances: ComputerResourceAffordances
    limits: ComputerExecutionLimits

    def __post_init__(self) -> None:
        _validate_declaration_scalars(self)
        object.__setattr__(
            self,
            "shell_profiles",
            _snapshot_shell_profiles(self.shell_profiles, platform_family=self.platform_family),
        )
        object.__setattr__(self, "affordances", _snapshot_affordances(self.affordances))
        object.__setattr__(
            self,
            "limits",
            _snapshot_limits(self.limits, platform_family=self.platform_family),
        )

    @classmethod
    def from_payload(cls, value: Any) -> ComputerResourceDescriptorDeclaration:
        return parse_computer_resource_descriptor_declaration(value)

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(_declaration_value(self))

    def __repr__(self) -> str:
        return "<Computer resource descriptor declaration>"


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


@dataclass(frozen=True, slots=True, init=False, repr=False)
class ComputerExecutionDirectPolicy:
    schema_id: str
    profile_id: str
    actor_id: str
    allowed_origins: tuple[str, str]
    risk_class: str
    trust_class: str
    containment: str
    presenter_id: str
    approval_method: str
    challenge_lifetime_seconds: int
    limits_digest: str

    def __init__(self) -> None:
        raise TypeError("ComputerExecutionDirectPolicy values must be host-sealed.")

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(_policy_value(self))

    @property
    def digest(self) -> str:
        return computer_execution_direct_policy_digest(self)

    def __repr__(self) -> str:
        return "<Computer execution direct policy>"


@dataclass(frozen=True, slots=True, init=False, repr=False)
class ComputerExecutionBinding:
    schema_id: str
    profile_id: str
    capability_name: str
    host_generation_id: str
    provider_id: str
    provider_plugin_id: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    contract_steward_plugin_id: str
    contract_id: str
    contract_digest: str
    runtime_sidecar_steward_plugin_id: str
    runtime_sidecar_contract_id: str
    runtime_sidecar_contract_digest: str
    resource_reference: str
    provider_resource_id: str
    resource_descriptor_revision: str
    resource_descriptor_digest: str
    physical_resource_lock_id: str
    platform_family: str
    principal_class: str
    principal_digest: str
    trust_class: str
    containment: str
    policy_digest: str
    limits_digest: str
    binding_digest: str

    def __init__(self) -> None:
        raise TypeError("ComputerExecutionBinding values must be host-sealed.")

    @property
    def payload(self) -> Mapping[str, Any]:
        return freeze_json_like(_binding_value(self))

    @property
    def digest(self) -> str:
        return self.binding_digest

    def __repr__(self) -> str:
        return "<Computer execution binding>"


def parse_computer_resource_shell_profile(
    value: Any,
    *,
    platform_family: str,
) -> ComputerResourceShellProfile:
    platform = _require_platform_family(platform_family)
    payload = _closed_object(value, _SHELL_PROFILE_FIELDS, "shell profile")
    profile = ComputerResourceShellProfile(
        shell_profile_id=payload["shell_profile_id"],
        executable=payload["executable"],
        executable_revision=payload["executable_revision"],
        dialect_id=payload["dialect_id"],
    )
    _require_absolute_executable(profile.executable, platform_family=platform)
    return profile


def parse_computer_execution_limits(
    value: Any,
    *,
    platform_family: str | None = None,
) -> ComputerExecutionLimits:
    payload = _closed_object(value, _LIMIT_FIELDS, "computer execution limits")
    limits = ComputerExecutionLimits(
        schema_id=payload["schema_id"],
        deadline_milliseconds=payload["deadline_milliseconds"],
        stdout_bytes=payload["stdout_bytes"],
        stderr_bytes=payload["stderr_bytes"],
        argument_count=payload["argument_count"],
        argument_bytes=payload["argument_bytes"],
        aggregate_argument_bytes=payload["aggregate_argument_bytes"],
        command_line_limit=payload["command_line_limit"],
        command_line_unit=payload["command_line_unit"],
        concurrency=payload["concurrency"],
    )
    if platform_family is not None:
        _require_limits_platform(limits, _require_platform_family(platform_family))
    return limits


def parse_computer_resource_affordances(value: Any) -> ComputerResourceAffordances:
    payload = _closed_object(value, _AFFORDANCE_FIELDS, "computer resource affordances")
    return ComputerResourceAffordances(
        filesystem=payload["filesystem"],
        network=payload["network"],
        persistence=payload["persistence"],
        stdin=payload["stdin"],
        pty=payload["pty"],
        streaming=payload["streaming"],
        background=payload["background"],
        descendant_lifetime=payload["descendant_lifetime"],
    )


def parse_computer_resource_descriptor_declaration(
    value: Any,
) -> ComputerResourceDescriptorDeclaration:
    payload = _closed_object(value, _DECLARATION_FIELDS, "resource declaration")
    platform_family = _require_platform_family(payload["platform_family"])
    shell_values = _require_array(payload["shell_profiles"], "shell_profiles")
    _require_array_maximum(
        shell_values,
        "shell_profiles",
        maximum=COMPUTER_RESOURCE_MAX_SHELL_PROFILES,
    )
    return ComputerResourceDescriptorDeclaration(
        schema_id=payload["schema_id"],
        provider_resource_id=payload["provider_resource_id"],
        provider_principal_revision=payload["provider_principal_revision"],
        display_label=payload["display_label"],
        target_kind=payload["target_kind"],
        platform_family=platform_family,
        platform_release=payload["platform_release"],
        platform_build=payload["platform_build"],
        architecture=payload["architecture"],
        shell_profiles=tuple(
            parse_computer_resource_shell_profile(item, platform_family=platform_family)
            for item in shell_values
        ),
        principal_class=payload["principal_class"],
        trust_class=payload["trust_class"],
        containment=payload["containment"],
        affordances=parse_computer_resource_affordances(payload["affordances"]),
        limits=parse_computer_execution_limits(
            payload["limits"],
            platform_family=platform_family,
        ),
    )


def revalidate_computer_resource_descriptor_declaration(
    value: Any,
) -> ComputerResourceDescriptorDeclaration:
    if type(value) is not ComputerResourceDescriptorDeclaration:
        raise ComputerResourceBindingValidationError(
            "resource declaration must be a ComputerResourceDescriptorDeclaration."
        )
    snapshot = parse_computer_resource_descriptor_declaration(value.payload)
    if snapshot != value:
        raise ComputerResourceBindingValidationError("resource declaration is invalid.")
    return value


def _snapshot_computer_resource_descriptor_declaration(
    value: Any,
) -> ComputerResourceDescriptorDeclaration:
    if type(value) is not ComputerResourceDescriptorDeclaration:
        raise ComputerResourceBindingValidationError(
            "resource declaration must be a ComputerResourceDescriptorDeclaration."
        )
    try:
        return parse_computer_resource_descriptor_declaration(value.payload)
    except ComputerResourceBindingValidationError:
        raise
    except Exception:
        raise ComputerResourceBindingValidationError(
            "resource declaration could not be snapshotted."
        ) from None


def _seal_computer_resource_parts(
    *,
    declaration: ComputerResourceDescriptorDeclaration,
    resource_reference: str,
    provider_id: str,
    provider_plugin_id: str,
    capability_name: str,
    risk_class: str,
    activated_manifest_digest: str,
    runtime_artifact_revision: str,
    contract_steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
    runtime_sidecar_steward_plugin_id: str,
    runtime_sidecar_contract_id: str,
    runtime_sidecar_contract_digest: str,
    argument_transport_id: str,
    host_platform_family: str,
    host_platform_release: str,
    host_platform_build: str,
    host_architecture: str,
) -> tuple[
    ComputerResourceDescriptor,
    ComputerResourceDescriptorDeclaration,
    str,
    str,
    str,
    str,
    tuple[str, str, str],
]:
    """Snapshot untrusted declaration state and validate exact runtime evidence."""

    declaration = _snapshot_computer_resource_descriptor_declaration(declaration)
    provider_id = _require_identifier("provider_id", provider_id)
    provider_plugin_id = _require_identifier("provider_plugin_id", provider_plugin_id)
    _require_literal("capability_name", capability_name, COMPUTER_EXECUTE_CAPABILITY_NAME)
    _require_literal("risk_class", risk_class, COMPUTER_EXECUTION_DIRECT_RISK_CLASS)
    activated_manifest_digest = _require_sha256(
        "activated_manifest_digest",
        activated_manifest_digest,
    )
    runtime_artifact_revision = _require_sha256(
        "runtime_artifact_revision",
        runtime_artifact_revision,
    )

    platform = _require_platform_family(host_platform_family)
    release = _require_platform_field(
        "host_platform_release",
        host_platform_release,
        empty=False,
    )
    build = _require_platform_field(
        "host_platform_build",
        host_platform_build,
        empty=True,
    )
    architecture = _require_platform_field(
        "host_architecture",
        host_architecture,
        empty=False,
    )
    if (
        declaration.platform_family,
        declaration.platform_release,
        declaration.platform_build,
        declaration.architecture,
    ) != (platform, release, build, architecture):
        raise ComputerResourceBindingValidationError(
            "provider platform claims do not match trusted host facts."
        )

    expected_contract_id, expected_contract_digest, expected_transport = _platform_contract(
        platform
    )
    contract_tuple = (
        _require_identifier("contract_steward_plugin_id", contract_steward_plugin_id),
        _require_identifier("contract_id", contract_id),
        _require_sha256("contract_digest", contract_digest),
    )
    expected_tuple = (
        COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        expected_contract_id,
        expected_contract_digest,
    )
    if contract_tuple != expected_tuple:
        raise ComputerResourceBindingValidationError(
            "computer resource contract does not match the trusted platform."
        )
    sidecar_tuple = (
        _require_identifier(
            "runtime_sidecar_steward_plugin_id",
            runtime_sidecar_steward_plugin_id,
        ),
        _require_identifier("runtime_sidecar_contract_id", runtime_sidecar_contract_id),
        _require_sha256(
            "runtime_sidecar_contract_digest",
            runtime_sidecar_contract_digest,
        ),
    )
    if sidecar_tuple != contract_tuple:
        raise ComputerResourceBindingValidationError(
            "runtime sidecar must equal the exact source contract tuple."
        )
    _require_literal("argument_transport_id", argument_transport_id, expected_transport)

    semantic = {
        "schema_id": COMPUTER_RESOURCE_DESCRIPTOR_SCHEMA_ID,
        "display_label": declaration.display_label,
        "target_kind": COMPUTER_RESOURCE_TARGET_LOCAL_CURRENT_HOST,
        "platform_family": platform,
        "platform_release": release,
        "platform_build": build,
        "architecture": architecture,
        "contract_steward_plugin_id": contract_tuple[0],
        "contract_id": contract_tuple[1],
        "contract_digest": contract_tuple[2],
        "argument_transport_id": argument_transport_id,
        "shell_profiles": [_shell_profile_value(profile) for profile in declaration.shell_profiles],
        "principal_class": COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
        "trust_class": COMPUTER_RESOURCE_TRUSTED_HOST,
        "containment": COMPUTER_RESOURCE_CONTAINMENT_NONE,
        "affordances": _affordances_value(declaration.affordances),
        "limits": _limits_value(declaration.limits),
    }
    digest = _sha256_envelope(
        COMPUTER_RESOURCE_DESCRIPTOR_DIGEST_PROTOCOL,
        "descriptor",
        semantic,
    )
    descriptor = _new_descriptor(
        resource_reference=_require_uuid("resource_reference", resource_reference),
        descriptor_revision=digest,
        descriptor_digest=digest,
        display_label=declaration.display_label,
        target_kind=COMPUTER_RESOURCE_TARGET_LOCAL_CURRENT_HOST,
        platform_family=platform,
        platform_release=release,
        platform_build=build,
        architecture=architecture,
        contract_steward_plugin_id=contract_tuple[0],
        contract_id=contract_tuple[1],
        contract_digest=contract_tuple[2],
        argument_transport_id=argument_transport_id,
        shell_profiles=_snapshot_shell_profiles(
            declaration.shell_profiles,
            platform_family=platform,
        ),
        principal_class=COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
        trust_class=COMPUTER_RESOURCE_TRUSTED_HOST,
        containment=COMPUTER_RESOURCE_CONTAINMENT_NONE,
        affordances=_snapshot_affordances(declaration.affordances),
        limits=_snapshot_limits(declaration.limits, platform_family=platform),
    )
    _validate_descriptor(descriptor)
    return (
        descriptor,
        declaration,
        provider_id,
        provider_plugin_id,
        activated_manifest_digest,
        runtime_artifact_revision,
        sidecar_tuple,
    )


def seal_computer_resource_descriptor(
    *,
    declaration: ComputerResourceDescriptorDeclaration,
    resource_reference: str,
    provider_id: str,
    provider_plugin_id: str,
    capability_name: str,
    risk_class: str,
    activated_manifest_digest: str,
    runtime_artifact_revision: str,
    contract_steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
    runtime_sidecar_steward_plugin_id: str,
    runtime_sidecar_contract_id: str,
    runtime_sidecar_contract_digest: str,
    argument_transport_id: str,
    host_platform_family: str,
    host_platform_release: str,
    host_platform_build: str,
    host_architecture: str,
) -> ComputerResourceDescriptor:
    """Author a deeply snapshotted provider-free descriptor for safe inspection only."""

    descriptor, *_ = _seal_computer_resource_parts(
        declaration=declaration,
        resource_reference=resource_reference,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=capability_name,
        risk_class=risk_class,
        activated_manifest_digest=activated_manifest_digest,
        runtime_artifact_revision=runtime_artifact_revision,
        contract_steward_plugin_id=contract_steward_plugin_id,
        contract_id=contract_id,
        contract_digest=contract_digest,
        runtime_sidecar_steward_plugin_id=runtime_sidecar_steward_plugin_id,
        runtime_sidecar_contract_id=runtime_sidecar_contract_id,
        runtime_sidecar_contract_digest=runtime_sidecar_contract_digest,
        argument_transport_id=argument_transport_id,
        host_platform_family=host_platform_family,
        host_platform_release=host_platform_release,
        host_platform_build=host_platform_build,
        host_architecture=host_architecture,
    )
    return descriptor


def seal_mounted_computer_resource(
    *,
    host_generation_id: str,
    declaration: ComputerResourceDescriptorDeclaration,
    resource_reference: str,
    provider_id: str,
    provider_plugin_id: str,
    capability_name: str,
    risk_class: str,
    activated_manifest_digest: str,
    runtime_artifact_revision: str,
    contract_steward_plugin_id: str,
    contract_id: str,
    contract_digest: str,
    runtime_sidecar_steward_plugin_id: str,
    runtime_sidecar_contract_id: str,
    runtime_sidecar_contract_digest: str,
    argument_transport_id: str,
    host_platform_family: str,
    host_platform_release: str,
    host_platform_build: str,
    host_architecture: str,
) -> ComputerResourceMountedSeal:
    """Retain the exact private declaration association for one mounted generation."""

    (
        descriptor,
        declaration_snapshot,
        provider_id,
        provider_plugin_id,
        activated_manifest_digest,
        runtime_artifact_revision,
        sidecar_tuple,
    ) = _seal_computer_resource_parts(
        declaration=declaration,
        resource_reference=resource_reference,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=capability_name,
        risk_class=risk_class,
        activated_manifest_digest=activated_manifest_digest,
        runtime_artifact_revision=runtime_artifact_revision,
        contract_steward_plugin_id=contract_steward_plugin_id,
        contract_id=contract_id,
        contract_digest=contract_digest,
        runtime_sidecar_steward_plugin_id=runtime_sidecar_steward_plugin_id,
        runtime_sidecar_contract_id=runtime_sidecar_contract_id,
        runtime_sidecar_contract_digest=runtime_sidecar_contract_digest,
        argument_transport_id=argument_transport_id,
        host_platform_family=host_platform_family,
        host_platform_release=host_platform_release,
        host_platform_build=host_platform_build,
        host_architecture=host_architecture,
    )
    return _new_mounted_seal(
        descriptor=descriptor,
        declaration_snapshot=declaration_snapshot,
        host_generation_id=_require_uuid("host_generation_id", host_generation_id),
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        activated_manifest_digest=activated_manifest_digest,
        runtime_artifact_revision=runtime_artifact_revision,
        runtime_sidecar_steward_plugin_id=sidecar_tuple[0],
        runtime_sidecar_contract_id=sidecar_tuple[1],
        runtime_sidecar_contract_digest=sidecar_tuple[2],
    )


def revalidate_mounted_computer_resource(
    value: Any,
    *,
    declaration: ComputerResourceDescriptorDeclaration | None = None,
) -> ComputerResourceMountedSeal:
    """Revalidate one host seal and optionally require exact resolver re-resolution."""

    if type(value) is not ComputerResourceMountedSeal:
        raise ComputerResourceBindingValidationError(
            "mounted resource must be a ComputerResourceMountedSeal."
        )
    _require_uuid("host_generation_id", value._host_generation_id)
    revalidate_computer_resource_descriptor(value._descriptor)
    declaration_snapshot = _snapshot_computer_resource_descriptor_declaration(
        value._declaration_snapshot
    )
    expected_descriptor = seal_computer_resource_descriptor(
        declaration=declaration_snapshot,
        resource_reference=value._descriptor.resource_reference,
        provider_id=value._provider_id,
        provider_plugin_id=value._provider_plugin_id,
        capability_name=COMPUTER_EXECUTE_CAPABILITY_NAME,
        risk_class=COMPUTER_EXECUTION_DIRECT_RISK_CLASS,
        activated_manifest_digest=value._activated_manifest_digest,
        runtime_artifact_revision=value._runtime_artifact_revision,
        contract_steward_plugin_id=value._descriptor.contract_steward_plugin_id,
        contract_id=value._descriptor.contract_id,
        contract_digest=value._descriptor.contract_digest,
        runtime_sidecar_steward_plugin_id=(value._runtime_sidecar_steward_plugin_id),
        runtime_sidecar_contract_id=value._runtime_sidecar_contract_id,
        runtime_sidecar_contract_digest=value._runtime_sidecar_contract_digest,
        argument_transport_id=value._descriptor.argument_transport_id,
        host_platform_family=value._descriptor.platform_family,
        host_platform_release=value._descriptor.platform_release,
        host_platform_build=value._descriptor.platform_build,
        host_architecture=value._descriptor.architecture,
    )
    if expected_descriptor != value._descriptor:
        raise ComputerResourceBindingValidationError("mounted resource seal is invalid.")
    if declaration is not None:
        current = _snapshot_computer_resource_descriptor_declaration(declaration)
        if current != declaration_snapshot:
            raise ComputerResourceBindingValidationError(
                "resolved declaration drifted from the mounted resource seal."
            )
    return value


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


def revalidate_computer_execution_limits(
    value: Any,
    *,
    platform_family: str | None = None,
) -> ComputerExecutionLimits:
    if type(value) is not ComputerExecutionLimits:
        raise ComputerResourceBindingValidationError("limits must be ComputerExecutionLimits.")
    snapshot = parse_computer_execution_limits(
        value.payload,
        platform_family=platform_family,
    )
    if snapshot != value:
        raise ComputerResourceBindingValidationError("computer execution limits are invalid.")
    return value


def revalidate_computer_execution_request_against_limits(
    request: ComputerExecutionRequest,
    *,
    limits: ComputerExecutionLimits,
) -> ComputerExecutionRequest:
    """Copy and validate one provider request against its sealed limits."""

    if type(request) is not ComputerExecutionRequest:
        raise ComputerResourceBindingValidationError("request must be a ComputerExecutionRequest.")
    if type(limits) is not ComputerExecutionLimits:
        raise ComputerResourceBindingValidationError("limits must be ComputerExecutionLimits.")

    limits_snapshot = parse_computer_execution_limits(limits.payload)
    if limits_snapshot != limits:
        raise ComputerResourceBindingValidationError("computer execution limits are invalid.")
    try:
        request_snapshot = ComputerExecutionRequest.from_payload(
            request.payload,
            contract_id=request.contract_id,
        )
    except ComputerExecutionContractValidationError:
        raise ComputerResourceBindingValidationError(
            "computer execution request is invalid."
        ) from None

    arguments = request_snapshot.arguments
    if len(arguments) > limits_snapshot.argument_count:
        raise ComputerResourceBindingValidationError(
            "computer execution request exceeds the sealed argument count."
        )
    aggregate_argument_bytes = 0
    for argument in arguments:
        argument_bytes = len(argument.encode("utf-8"))
        if argument_bytes > limits_snapshot.argument_bytes:
            raise ComputerResourceBindingValidationError(
                "computer execution request exceeds the sealed per-argument byte limit."
            )
        aggregate_argument_bytes += argument_bytes
        if aggregate_argument_bytes > limits_snapshot.aggregate_argument_bytes:
            raise ComputerResourceBindingValidationError(
                "computer execution request exceeds the sealed aggregate argument byte limit."
            )

    if request_snapshot.contract_id == COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID:
        if limits_snapshot.command_line_limit is not None:
            raise ComputerResourceBindingValidationError(
                "POSIX computer execution requires a null command-line limit."
            )
    else:
        if limits_snapshot.command_line_limit is None:
            raise ComputerResourceBindingValidationError(
                "Windows computer execution requires a command-line limit."
            )
        try:
            render_windows_msvcrt_command_line(
                request_snapshot,
                maximum_utf16_code_units=limits_snapshot.command_line_limit,
            )
        except ComputerExecutionContractValidationError:
            raise ComputerResourceBindingValidationError(
                "computer execution request exceeds the sealed Windows command-line limit."
            ) from None

    return request_snapshot


def computer_execution_limits_digest(limits: ComputerExecutionLimits) -> str:
    revalidate_computer_execution_limits(limits)
    return _sha256_envelope(
        COMPUTER_EXECUTION_LIMITS_DIGEST_PROTOCOL,
        "limits",
        _limits_value(limits),
    )


def seal_computer_execution_direct_policy(
    *,
    limits: ComputerExecutionLimits,
) -> ComputerExecutionDirectPolicy:
    revalidate_computer_execution_limits(limits)
    return _new_policy(limits_digest=computer_execution_limits_digest(limits))


def parse_computer_execution_direct_policy(
    value: Any,
) -> ComputerExecutionDirectPolicy:
    payload = _closed_object(value, _POLICY_FIELDS, "computer execution direct policy")
    _validate_policy_payload(payload)
    return _new_policy(limits_digest=payload["limits_digest"])


def revalidate_computer_execution_direct_policy(
    value: Any,
) -> ComputerExecutionDirectPolicy:
    if type(value) is not ComputerExecutionDirectPolicy:
        raise ComputerResourceBindingValidationError(
            "policy must be ComputerExecutionDirectPolicy."
        )
    snapshot = parse_computer_execution_direct_policy(value.payload)
    if snapshot != value:
        raise ComputerResourceBindingValidationError("computer execution policy is invalid.")
    return value


def computer_execution_direct_policy_digest(
    policy: ComputerExecutionDirectPolicy,
) -> str:
    revalidate_computer_execution_direct_policy(policy)
    return _sha256_envelope(
        COMPUTER_EXECUTION_POLICY_DIGEST_PROTOCOL,
        "policy",
        _policy_value(policy),
    )


def computer_execution_policy_digest(policy: ComputerExecutionDirectPolicy) -> str:
    """Alias matching the schema's shorter policy-digest terminology."""

    return computer_execution_direct_policy_digest(policy)


def seal_computer_execution_binding(
    *,
    mounted_resource: ComputerResourceMountedSeal,
    policy: ComputerExecutionDirectPolicy,
    host_principal_revision: str,
) -> ComputerExecutionBinding:
    """Seal private runtime provenance without retaining either raw principal revision."""

    mounted_resource = revalidate_mounted_computer_resource(mounted_resource)
    descriptor = mounted_resource._descriptor
    declaration = mounted_resource._declaration_snapshot
    revalidate_computer_execution_direct_policy(policy)
    limits_digest = computer_execution_limits_digest(descriptor.limits)
    if policy.limits_digest != limits_digest:
        raise ComputerResourceBindingValidationError(
            "policy limits do not equal the resource limits."
        )
    sidecar_tuple = (
        mounted_resource._runtime_sidecar_steward_plugin_id,
        mounted_resource._runtime_sidecar_contract_id,
        _require_sha256(
            "runtime_sidecar_contract_digest",
            mounted_resource._runtime_sidecar_contract_digest,
        ),
    )
    descriptor_contract = (
        descriptor.contract_steward_plugin_id,
        descriptor.contract_id,
        descriptor.contract_digest,
    )
    if sidecar_tuple != descriptor_contract:
        raise ComputerResourceBindingValidationError(
            "runtime sidecar must equal the descriptor contract."
        )
    principal_digest = computer_resource_principal_digest(
        platform_family=descriptor.platform_family,
        host_principal_revision=host_principal_revision,
    )
    values: dict[str, Any] = {
        "schema_id": COMPUTER_EXECUTION_BINDING_SCHEMA_ID,
        "profile_id": COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
        "capability_name": COMPUTER_EXECUTE_CAPABILITY_NAME,
        "host_generation_id": mounted_resource._host_generation_id,
        "provider_id": _require_identifier(
            "provider_id",
            mounted_resource._provider_id,
        ),
        "provider_plugin_id": _require_identifier(
            "provider_plugin_id",
            mounted_resource._provider_plugin_id,
        ),
        "activated_manifest_digest": _require_sha256(
            "activated_manifest_digest",
            mounted_resource._activated_manifest_digest,
        ),
        "runtime_artifact_revision": _require_sha256(
            "runtime_artifact_revision",
            mounted_resource._runtime_artifact_revision,
        ),
        "contract_steward_plugin_id": descriptor.contract_steward_plugin_id,
        "contract_id": descriptor.contract_id,
        "contract_digest": descriptor.contract_digest,
        "runtime_sidecar_steward_plugin_id": sidecar_tuple[0],
        "runtime_sidecar_contract_id": sidecar_tuple[1],
        "runtime_sidecar_contract_digest": sidecar_tuple[2],
        "resource_reference": descriptor.resource_reference,
        "provider_resource_id": declaration.provider_resource_id,
        "resource_descriptor_revision": descriptor.descriptor_revision,
        "resource_descriptor_digest": descriptor.descriptor_digest,
        "physical_resource_lock_id": computer_resource_physical_lock_id(),
        "platform_family": descriptor.platform_family,
        "principal_class": COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
        "principal_digest": principal_digest,
        "trust_class": COMPUTER_RESOURCE_TRUSTED_HOST,
        "containment": COMPUTER_RESOURCE_CONTAINMENT_NONE,
        "policy_digest": computer_execution_direct_policy_digest(policy),
        "limits_digest": limits_digest,
    }
    binding_digest = _sha256_envelope(
        COMPUTER_EXECUTION_BINDING_DIGEST_PROTOCOL,
        "binding",
        values,
    )
    binding = _new_binding(**values, binding_digest=binding_digest)
    _validate_binding(binding)
    return binding


def parse_computer_execution_binding(value: Any) -> ComputerExecutionBinding:
    payload = _closed_object(value, _BINDING_FIELDS, "computer execution binding")
    binding = _new_binding(**payload)
    _validate_binding(binding)
    return binding


def revalidate_computer_execution_binding(value: Any) -> ComputerExecutionBinding:
    if type(value) is not ComputerExecutionBinding:
        raise ComputerResourceBindingValidationError("binding must be a ComputerExecutionBinding.")
    snapshot = parse_computer_execution_binding(value.payload)
    if snapshot != value:
        raise ComputerResourceBindingValidationError("computer execution binding is invalid.")
    return value


def revalidate_computer_execution_binding_against_mounted_resource(
    value: Any,
    *,
    mounted_resource: ComputerResourceMountedSeal,
    declaration: ComputerResourceDescriptorDeclaration,
) -> ComputerExecutionBinding:
    """Require one binding to equal the identity of one freshly resolved mount."""

    mounted_resource = revalidate_mounted_computer_resource(
        mounted_resource,
        declaration=declaration,
    )
    binding = revalidate_computer_execution_binding(value)
    descriptor = mounted_resource._descriptor
    mounted_declaration = mounted_resource._declaration_snapshot
    expected = (
        COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
        COMPUTER_EXECUTE_CAPABILITY_NAME,
        mounted_resource._host_generation_id,
        mounted_resource._provider_id,
        mounted_resource._provider_plugin_id,
        mounted_resource._activated_manifest_digest,
        mounted_resource._runtime_artifact_revision,
        descriptor.contract_steward_plugin_id,
        descriptor.contract_id,
        descriptor.contract_digest,
        mounted_resource._runtime_sidecar_steward_plugin_id,
        mounted_resource._runtime_sidecar_contract_id,
        mounted_resource._runtime_sidecar_contract_digest,
        descriptor.resource_reference,
        mounted_declaration.provider_resource_id,
        descriptor.descriptor_revision,
        descriptor.descriptor_digest,
        computer_resource_physical_lock_id(),
        descriptor.platform_family,
        descriptor.principal_class,
        descriptor.trust_class,
        descriptor.containment,
        computer_execution_limits_digest(descriptor.limits),
    )
    observed = (
        binding.profile_id,
        binding.capability_name,
        binding.host_generation_id,
        binding.provider_id,
        binding.provider_plugin_id,
        binding.activated_manifest_digest,
        binding.runtime_artifact_revision,
        binding.contract_steward_plugin_id,
        binding.contract_id,
        binding.contract_digest,
        binding.runtime_sidecar_steward_plugin_id,
        binding.runtime_sidecar_contract_id,
        binding.runtime_sidecar_contract_digest,
        binding.resource_reference,
        binding.provider_resource_id,
        binding.resource_descriptor_revision,
        binding.resource_descriptor_digest,
        binding.physical_resource_lock_id,
        binding.platform_family,
        binding.principal_class,
        binding.trust_class,
        binding.containment,
        binding.limits_digest,
    )
    if observed != expected:
        raise ComputerResourceBindingValidationError(
            "computer execution binding does not match the mounted resource."
        )
    return binding


def computer_execution_binding_digest(binding: ComputerExecutionBinding) -> str:
    revalidate_computer_execution_binding(binding)
    return _computer_execution_binding_digest_unchecked(binding)


def _validate_declaration_scalars(
    declaration: ComputerResourceDescriptorDeclaration,
) -> None:
    _require_literal(
        "schema_id",
        declaration.schema_id,
        COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID,
    )
    _require_identifier("provider_resource_id", declaration.provider_resource_id)
    _require_opaque_revision(
        "provider_principal_revision",
        declaration.provider_principal_revision,
    )
    _require_bounded_text(
        "display_label",
        declaration.display_label,
        maximum_utf8_bytes=COMPUTER_RESOURCE_MAX_DISPLAY_LABEL_BYTES,
        empty=False,
    )
    _require_literal(
        "target_kind",
        declaration.target_kind,
        COMPUTER_RESOURCE_TARGET_LOCAL_CURRENT_HOST,
    )
    platform = _require_platform_family(declaration.platform_family)
    _require_platform_field("platform_release", declaration.platform_release, empty=False)
    _require_platform_field("platform_build", declaration.platform_build, empty=True)
    _require_platform_field("architecture", declaration.architecture, empty=False)
    _require_literal(
        "principal_class",
        declaration.principal_class,
        COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
    )
    _require_literal(
        "trust_class",
        declaration.trust_class,
        COMPUTER_RESOURCE_TRUSTED_HOST,
    )
    _require_literal(
        "containment",
        declaration.containment,
        COMPUTER_RESOURCE_CONTAINMENT_NONE,
    )
    if type(declaration.shell_profiles) is not tuple:
        raise ComputerResourceBindingValidationError("shell_profiles must be an immutable tuple.")
    if type(declaration.affordances) is not ComputerResourceAffordances:
        raise ComputerResourceBindingValidationError(
            "affordances must be ComputerResourceAffordances."
        )
    if type(declaration.limits) is not ComputerExecutionLimits:
        raise ComputerResourceBindingValidationError("limits must be ComputerExecutionLimits.")
    _require_limits_platform(declaration.limits, platform)


def _validate_limits_fields(limits: ComputerExecutionLimits) -> None:
    _require_literal("schema_id", limits.schema_id, COMPUTER_EXECUTION_LIMITS_SCHEMA_ID)
    _require_integer_range(
        "deadline_milliseconds",
        limits.deadline_milliseconds,
        minimum=1,
        maximum=COMPUTER_EXECUTION_MAX_DEADLINE_MILLISECONDS,
    )
    _require_integer_range(
        "stdout_bytes",
        limits.stdout_bytes,
        minimum=1,
        maximum=COMPUTER_EXECUTION_MAX_STREAM_BYTES,
    )
    _require_integer_range(
        "stderr_bytes",
        limits.stderr_bytes,
        minimum=1,
        maximum=COMPUTER_EXECUTION_MAX_STREAM_BYTES,
    )
    _require_integer_range(
        "argument_count",
        limits.argument_count,
        minimum=1,
        maximum=COMPUTER_EXECUTION_MAX_ARGUMENT_COUNT,
    )
    _require_integer_range(
        "argument_bytes",
        limits.argument_bytes,
        minimum=1,
        maximum=COMPUTER_EXECUTION_MAX_ARGUMENT_BYTES,
    )
    aggregate_maximum = min(
        COMPUTER_EXECUTION_MAX_AGGREGATE_ARGUMENT_BYTES,
        limits.argument_count * limits.argument_bytes,
    )
    _require_integer_range(
        "aggregate_argument_bytes",
        limits.aggregate_argument_bytes,
        minimum=limits.argument_bytes,
        maximum=aggregate_maximum,
    )
    _require_integer_range("concurrency", limits.concurrency, minimum=1, maximum=1)
    posix_pair = (None, "none")
    windows_pair = (
        COMPUTER_EXECUTION_WINDOWS_COMMAND_LINE_LIMIT,
        "utf16_code_units",
    )
    if (limits.command_line_limit, limits.command_line_unit) not in {
        posix_pair,
        windows_pair,
    }:
        raise ComputerResourceBindingValidationError(
            "command-line limits do not match an accepted transport."
        )
    if limits.command_line_limit is not None and type(limits.command_line_limit) is not int:
        raise ComputerResourceBindingValidationError(
            "command_line_limit must be an integer or null."
        )
    if type(limits.command_line_unit) is not str:
        raise ComputerResourceBindingValidationError("command_line_unit must be a string.")


def _require_limits_platform(
    limits: ComputerExecutionLimits,
    platform_family: str,
) -> None:
    _validate_limits_fields(limits)
    expected = (
        (None, "none")
        if platform_family in _POSIX_PLATFORM_FAMILIES
        else (COMPUTER_EXECUTION_WINDOWS_COMMAND_LINE_LIMIT, "utf16_code_units")
    )
    if (limits.command_line_limit, limits.command_line_unit) != expected:
        raise ComputerResourceBindingValidationError(
            "command-line limits do not match platform_family."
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


def _validate_policy_payload(payload: Mapping[str, Any]) -> None:
    _require_literal(
        "schema_id",
        payload["schema_id"],
        COMPUTER_EXECUTION_DIRECT_POLICY_SCHEMA_ID,
    )
    _require_literal("profile_id", payload["profile_id"], COMPUTER_EXECUTION_DIRECT_PROFILE_ID)
    _require_literal("actor_id", payload["actor_id"], COMPUTER_EXECUTION_DIRECT_ACTOR_ID)
    origins = _require_array(payload["allowed_origins"], "allowed_origins")
    if len(origins) != len(COMPUTER_EXECUTION_DIRECT_ALLOWED_ORIGINS):
        raise ComputerResourceBindingValidationError(
            "allowed_origins must contain exactly two values."
        )
    if tuple(origins) != COMPUTER_EXECUTION_DIRECT_ALLOWED_ORIGINS or any(
        type(item) is not str for item in origins
    ):
        raise ComputerResourceBindingValidationError("allowed_origins are invalid.")
    _require_literal("risk_class", payload["risk_class"], COMPUTER_EXECUTION_DIRECT_RISK_CLASS)
    _require_literal("trust_class", payload["trust_class"], COMPUTER_RESOURCE_TRUSTED_HOST)
    _require_literal("containment", payload["containment"], COMPUTER_RESOURCE_CONTAINMENT_NONE)
    _require_literal(
        "presenter_id",
        payload["presenter_id"],
        COMPUTER_EXECUTION_DIRECT_PRESENTER_ID,
    )
    _require_literal(
        "approval_method",
        payload["approval_method"],
        COMPUTER_EXECUTION_DIRECT_APPROVAL_METHOD,
    )
    _require_integer_range(
        "challenge_lifetime_seconds",
        payload["challenge_lifetime_seconds"],
        minimum=COMPUTER_EXECUTION_DIRECT_CHALLENGE_LIFETIME_SECONDS,
        maximum=COMPUTER_EXECUTION_DIRECT_CHALLENGE_LIFETIME_SECONDS,
    )
    _require_sha256("limits_digest", payload["limits_digest"])


def _validate_binding(binding: ComputerExecutionBinding) -> None:
    if type(binding) is not ComputerExecutionBinding:
        raise ComputerResourceBindingValidationError("binding must be a ComputerExecutionBinding.")
    _require_literal(
        "schema_id",
        binding.schema_id,
        COMPUTER_EXECUTION_BINDING_SCHEMA_ID,
    )
    _require_literal("profile_id", binding.profile_id, COMPUTER_EXECUTION_DIRECT_PROFILE_ID)
    _require_literal(
        "capability_name",
        binding.capability_name,
        COMPUTER_EXECUTE_CAPABILITY_NAME,
    )
    _require_uuid("host_generation_id", binding.host_generation_id)
    _require_identifier("provider_id", binding.provider_id)
    _require_identifier("provider_plugin_id", binding.provider_plugin_id)
    _require_sha256("activated_manifest_digest", binding.activated_manifest_digest)
    _require_sha256("runtime_artifact_revision", binding.runtime_artifact_revision)
    platform = _require_platform_family(binding.platform_family)
    expected_contract_id, expected_contract_digest, _ = _platform_contract(platform)
    contract_tuple = (
        _require_identifier(
            "contract_steward_plugin_id",
            binding.contract_steward_plugin_id,
        ),
        _require_identifier("contract_id", binding.contract_id),
        _require_sha256("contract_digest", binding.contract_digest),
    )
    if contract_tuple != (
        COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID,
        expected_contract_id,
        expected_contract_digest,
    ):
        raise ComputerResourceBindingValidationError(
            "binding contract does not match platform_family."
        )
    sidecar_tuple = (
        _require_identifier(
            "runtime_sidecar_steward_plugin_id",
            binding.runtime_sidecar_steward_plugin_id,
        ),
        _require_identifier(
            "runtime_sidecar_contract_id",
            binding.runtime_sidecar_contract_id,
        ),
        _require_sha256(
            "runtime_sidecar_contract_digest",
            binding.runtime_sidecar_contract_digest,
        ),
    )
    if sidecar_tuple != contract_tuple:
        raise ComputerResourceBindingValidationError(
            "binding runtime sidecar does not equal its source contract."
        )
    _require_uuid("resource_reference", binding.resource_reference)
    _require_identifier("provider_resource_id", binding.provider_resource_id)
    revision = _require_sha256(
        "resource_descriptor_revision",
        binding.resource_descriptor_revision,
    )
    descriptor_digest = _require_sha256(
        "resource_descriptor_digest",
        binding.resource_descriptor_digest,
    )
    if revision != descriptor_digest:
        raise ComputerResourceBindingValidationError(
            "resource descriptor revision must equal its digest."
        )
    if (
        _require_sha256("physical_resource_lock_id", binding.physical_resource_lock_id)
        != computer_resource_physical_lock_id()
    ):
        raise ComputerResourceBindingValidationError(
            "physical_resource_lock_id is not the v1 alias-collapsed identity."
        )
    _require_literal(
        "principal_class",
        binding.principal_class,
        COMPUTER_RESOURCE_PRINCIPAL_CURRENT_USER,
    )
    _require_sha256("principal_digest", binding.principal_digest)
    _require_literal("trust_class", binding.trust_class, COMPUTER_RESOURCE_TRUSTED_HOST)
    _require_literal("containment", binding.containment, COMPUTER_RESOURCE_CONTAINMENT_NONE)
    _require_sha256("policy_digest", binding.policy_digest)
    _require_sha256("limits_digest", binding.limits_digest)
    digest = _require_sha256("binding_digest", binding.binding_digest)
    if _computer_execution_binding_digest_unchecked(binding) != digest:
        raise ComputerResourceBindingValidationError("binding digest is invalid.")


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


def _new_policy(*, limits_digest: str) -> ComputerExecutionDirectPolicy:
    policy = object.__new__(ComputerExecutionDirectPolicy)
    values = {
        "schema_id": COMPUTER_EXECUTION_DIRECT_POLICY_SCHEMA_ID,
        "profile_id": COMPUTER_EXECUTION_DIRECT_PROFILE_ID,
        "actor_id": COMPUTER_EXECUTION_DIRECT_ACTOR_ID,
        "allowed_origins": COMPUTER_EXECUTION_DIRECT_ALLOWED_ORIGINS,
        "risk_class": COMPUTER_EXECUTION_DIRECT_RISK_CLASS,
        "trust_class": COMPUTER_RESOURCE_TRUSTED_HOST,
        "containment": COMPUTER_RESOURCE_CONTAINMENT_NONE,
        "presenter_id": COMPUTER_EXECUTION_DIRECT_PRESENTER_ID,
        "approval_method": COMPUTER_EXECUTION_DIRECT_APPROVAL_METHOD,
        "challenge_lifetime_seconds": COMPUTER_EXECUTION_DIRECT_CHALLENGE_LIFETIME_SECONDS,
        "limits_digest": _require_sha256("limits_digest", limits_digest),
    }
    for field_name, value in values.items():
        object.__setattr__(policy, field_name, value)
    _validate_policy_payload(_policy_value(policy))
    return policy


def _new_binding(**values: Any) -> ComputerExecutionBinding:
    binding = object.__new__(ComputerExecutionBinding)
    for field_name in _BINDING_FIELDS:
        if field_name not in values:
            raise ComputerResourceBindingValidationError(
                "computer execution binding fields are invalid."
            )
        object.__setattr__(binding, field_name, values[field_name])
    if set(values) != _BINDING_FIELDS:
        raise ComputerResourceBindingValidationError(
            "computer execution binding fields are invalid."
        )
    return binding


def _snapshot_shell_profiles(
    value: Any,
    *,
    platform_family: str,
) -> tuple[ComputerResourceShellProfile, ...]:
    if type(value) is not tuple:
        raise ComputerResourceBindingValidationError("shell_profiles must be an immutable tuple.")
    if len(value) > COMPUTER_RESOURCE_MAX_SHELL_PROFILES:
        raise ComputerResourceBindingValidationError(
            f"shell_profiles must contain at most {COMPUTER_RESOURCE_MAX_SHELL_PROFILES} items."
        )
    profiles: list[ComputerResourceShellProfile] = []
    profile_ids: set[str] = set()
    for item in value:
        if type(item) is not ComputerResourceShellProfile:
            raise ComputerResourceBindingValidationError(
                "shell_profiles must contain ComputerResourceShellProfile values."
            )
        profile = parse_computer_resource_shell_profile(
            item.payload,
            platform_family=platform_family,
        )
        if profile.shell_profile_id in profile_ids:
            raise ComputerResourceBindingValidationError(
                "shell_profiles must not repeat shell_profile_id."
            )
        profile_ids.add(profile.shell_profile_id)
        profiles.append(profile)
    return tuple(profiles)


def _snapshot_affordances(value: Any) -> ComputerResourceAffordances:
    if type(value) is not ComputerResourceAffordances:
        raise ComputerResourceBindingValidationError(
            "affordances must be ComputerResourceAffordances."
        )
    return parse_computer_resource_affordances(value.payload)


def _snapshot_limits(
    value: Any,
    *,
    platform_family: str,
) -> ComputerExecutionLimits:
    if type(value) is not ComputerExecutionLimits:
        raise ComputerResourceBindingValidationError("limits must be ComputerExecutionLimits.")
    return parse_computer_execution_limits(
        value.payload,
        platform_family=platform_family,
    )


def _shell_profile_value(profile: ComputerResourceShellProfile) -> dict[str, Any]:
    return {
        "shell_profile_id": profile.shell_profile_id,
        "executable": profile.executable,
        "executable_revision": profile.executable_revision,
        "dialect_id": profile.dialect_id,
    }


def _limits_value(limits: ComputerExecutionLimits) -> dict[str, Any]:
    return {
        "schema_id": limits.schema_id,
        "deadline_milliseconds": limits.deadline_milliseconds,
        "stdout_bytes": limits.stdout_bytes,
        "stderr_bytes": limits.stderr_bytes,
        "argument_count": limits.argument_count,
        "argument_bytes": limits.argument_bytes,
        "aggregate_argument_bytes": limits.aggregate_argument_bytes,
        "command_line_limit": limits.command_line_limit,
        "command_line_unit": limits.command_line_unit,
        "concurrency": limits.concurrency,
    }


def _affordances_value(affordances: ComputerResourceAffordances) -> dict[str, Any]:
    return {
        "filesystem": affordances.filesystem,
        "network": affordances.network,
        "persistence": affordances.persistence,
        "stdin": affordances.stdin,
        "pty": affordances.pty,
        "streaming": affordances.streaming,
        "background": affordances.background,
        "descendant_lifetime": affordances.descendant_lifetime,
    }


def _declaration_value(
    declaration: ComputerResourceDescriptorDeclaration,
) -> dict[str, Any]:
    return {
        "schema_id": declaration.schema_id,
        "provider_resource_id": declaration.provider_resource_id,
        "provider_principal_revision": declaration.provider_principal_revision,
        "display_label": declaration.display_label,
        "target_kind": declaration.target_kind,
        "platform_family": declaration.platform_family,
        "platform_release": declaration.platform_release,
        "platform_build": declaration.platform_build,
        "architecture": declaration.architecture,
        "shell_profiles": [_shell_profile_value(profile) for profile in declaration.shell_profiles],
        "principal_class": declaration.principal_class,
        "trust_class": declaration.trust_class,
        "containment": declaration.containment,
        "affordances": _affordances_value(declaration.affordances),
        "limits": _limits_value(declaration.limits),
    }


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


def _policy_value(policy: ComputerExecutionDirectPolicy) -> dict[str, Any]:
    return {
        "schema_id": policy.schema_id,
        "profile_id": policy.profile_id,
        "actor_id": policy.actor_id,
        "allowed_origins": list(policy.allowed_origins),
        "risk_class": policy.risk_class,
        "trust_class": policy.trust_class,
        "containment": policy.containment,
        "presenter_id": policy.presenter_id,
        "approval_method": policy.approval_method,
        "challenge_lifetime_seconds": policy.challenge_lifetime_seconds,
        "limits_digest": policy.limits_digest,
    }


def _binding_value(binding: ComputerExecutionBinding) -> dict[str, Any]:
    return {field_name: getattr(binding, field_name) for field_name in _BINDING_FIELDS}


def _computer_resource_descriptor_digest_unchecked(
    descriptor: ComputerResourceDescriptor,
) -> str:
    return _sha256_envelope(
        COMPUTER_RESOURCE_DESCRIPTOR_DIGEST_PROTOCOL,
        "descriptor",
        _descriptor_semantic_value(descriptor),
    )


def _computer_execution_binding_digest_unchecked(
    binding: ComputerExecutionBinding,
) -> str:
    value = _binding_value(binding)
    del value["binding_digest"]
    return _sha256_envelope(
        COMPUTER_EXECUTION_BINDING_DIGEST_PROTOCOL,
        "binding",
        value,
    )


def _sha256_envelope(protocol: str, field_name: str, value: Any) -> str:
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": protocol,
        field_name: value,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def _platform_contract(platform_family: str) -> tuple[str, str, str]:
    if platform_family in _POSIX_PLATFORM_FAMILIES:
        return (
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST,
            COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_POSIX_ARGV,
        )
    if platform_family == COMPUTER_RESOURCE_PLATFORM_WINDOWS:
        return (
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_DIGEST,
            COMPUTER_RESOURCE_ARGUMENT_TRANSPORT_WINDOWS_MSVCRT,
        )
    raise ComputerResourceBindingValidationError("platform_family is unsupported.")


def _closed_object(
    value: Any,
    expected_fields: frozenset[str],
    field_name: str,
) -> Mapping[str, Any]:
    if type(value) not in {dict, MappingProxyType}:
        raise ComputerResourceBindingValidationError(f"{field_name} must be an exact JSON object.")
    if any(type(key) is not str for key in value):
        raise ComputerResourceBindingValidationError(f"{field_name} keys must be exact strings.")
    if set(value) != expected_fields:
        raise ComputerResourceBindingValidationError(f"{field_name} fields are invalid.")
    return value


def _require_array(value: Any, field_name: str) -> Sequence[Any]:
    if type(value) not in {list, tuple, FrozenJsonArray}:
        raise ComputerResourceBindingValidationError(f"{field_name} must be an array.")
    return value


def _require_array_maximum(
    value: Sequence[Any],
    field_name: str,
    *,
    maximum: int,
) -> None:
    if len(value) > maximum:
        raise ComputerResourceBindingValidationError(
            f"{field_name} must contain at most {maximum} items."
        )


def _require_literal(field_name: str, value: Any, literal: str) -> str:
    if type(value) is not str or value != literal:
        raise ComputerResourceBindingValidationError(f"{field_name} is unsupported.")
    return value


def _require_identifier(field_name: str, value: Any) -> str:
    identifier = _require_bounded_text(
        field_name,
        value,
        maximum_utf8_bytes=COMPUTER_RESOURCE_MAX_IDENTIFIER_BYTES,
        empty=False,
    )
    if _IDENTIFIER_PATTERN.fullmatch(identifier) is None:
        raise ComputerResourceBindingValidationError(
            f"{field_name} must be a bounded lowercase dotted identifier."
        )
    return identifier


def _require_platform_family(value: Any) -> str:
    if type(value) is not str or value not in _PLATFORM_FAMILIES:
        raise ComputerResourceBindingValidationError("platform_family is unsupported.")
    return value


def _require_platform_field(field_name: str, value: Any, *, empty: bool) -> str:
    return _require_bounded_text(
        field_name,
        value,
        maximum_utf8_bytes=COMPUTER_RESOURCE_MAX_PLATFORM_FIELD_BYTES,
        empty=empty,
    )


def _require_executable_text(value: Any) -> str:
    executable = _require_bounded_text(
        "executable",
        value,
        maximum_utf8_bytes=COMPUTER_RESOURCE_MAX_EXECUTABLE_BYTES,
        empty=False,
    )
    if "\x00" in executable:
        raise ComputerResourceBindingValidationError("executable must not contain NUL.")
    return executable


def _require_absolute_executable(value: str, *, platform_family: str) -> None:
    path = (
        PurePosixPath(value)
        if platform_family in _POSIX_PLATFORM_FAMILIES
        else PureWindowsPath(value)
    )
    if not path.is_absolute():
        raise ComputerResourceBindingValidationError(
            "shell profile executable must be absolute for platform_family."
        )


def _require_opaque_revision(field_name: str, value: Any) -> str:
    revision = _require_bounded_text(
        field_name,
        value,
        maximum_utf8_bytes=COMPUTER_RESOURCE_MAX_OPAQUE_REVISION_BYTES,
        empty=False,
    )
    if "\x00" in revision or revision[0].isspace() or revision[-1].isspace():
        raise ComputerResourceBindingValidationError(
            f"{field_name} must not contain NUL or leading/trailing Unicode whitespace."
        )
    return revision


def _require_bounded_text(
    field_name: str,
    value: Any,
    *,
    maximum_utf8_bytes: int,
    empty: bool,
) -> str:
    if type(value) is not str:
        raise ComputerResourceBindingValidationError(f"{field_name} must be an exact string.")
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise ComputerResourceBindingValidationError(
            f"{field_name} must contain only Unicode scalar values."
        )
    if not empty and not value:
        raise ComputerResourceBindingValidationError(f"{field_name} must not be empty.")
    if len(value.encode("utf-8")) > maximum_utf8_bytes:
        raise ComputerResourceBindingValidationError(f"{field_name} exceeds its UTF-8 byte limit.")
    return value


def _require_sha256(field_name: str, value: Any) -> str:
    if type(value) is not str or _SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise ComputerResourceBindingValidationError(
            f"{field_name} must be a canonical SHA-256 digest."
        )
    return value


def _require_uuid(field_name: str, value: Any) -> str:
    if type(value) is not str:
        raise ComputerResourceBindingValidationError(f"{field_name} must be a canonical UUID.")
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise ComputerResourceBindingValidationError(
            f"{field_name} must be a canonical UUID."
        ) from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise ComputerResourceBindingValidationError(f"{field_name} must be a canonical UUID.")
    return value


def _require_integer_range(
    field_name: str,
    value: Any,
    *,
    minimum: int,
    maximum: int,
) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ComputerResourceBindingValidationError(
            f"{field_name} must be an integer from {minimum} through {maximum}."
        )
    return value


def _require_bool(field_name: str, value: Any) -> bool:
    if type(value) is not bool:
        raise ComputerResourceBindingValidationError(f"{field_name} must be boolean.")
    return value
